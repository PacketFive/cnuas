# cnuas, unified control plane

`cnuas` is the single, end-to-end control surface for the **Cnuas Virtual AI
HPC Infrastructure**. It ships as two front ends over one shared service layer:

* **`cnuas`** command-line tool for interactive and scripted control.
* **`cnuas-api`** REST service (FastAPI) for programmatic integration, with
  OpenAPI docs at `/docs`.

Because both front ends call the same `cnuas.service.CnuasService`, every CLI
capability is also a REST endpoint and vice versa.

## What it controls

| Domain | Backend | Transport |
|---|---|---|
| Switch fabric (CnuasSwitch) | `cnuas-vswitchd` | JSON over UNIX socket, 18 commands |
| GPU fabric (CnuasLink) | `cnuasgpu-link-switchd` | JSON over UNIX socket, 6 commands |
| GPUs (CnuasGPU) | `/dev/cnuasgpuN`, sysfs | ioctl `CNUASGPU_IOC_INFO` + sysfs |
| RDMA NICs (CnuasNIC) | `/sys/class/infiniband` | sysfs |
| Virtual machines | `cnuas-tools vm` | state files + subprocess |
| Sled BMCs | OpenBMC `x86-power-control` | Redfish over HTTPS |
| Platform | git tags, aggregation | inventory, health, versions |

## Install (development)

```bash
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -e cnuas
```

To run the test suite as well, install the `test` extra, which adds `pytest`
and `httpx`:

```bash
pip install -e 'cnuas[test]'
```

## CLI examples

```bash
cnuas system health
cnuas system inventory --json
cnuas switch ports
cnuas switch set-mode 2 STRICT_IB
cnuas switch sm status
cnuas fabric ports
cnuas gpu list
cnuas nic list
cnuas vm list
cnuas vm up vm-a --gpus 1
cnuas sled list
cnuas sled power vm-a
cnuas vm reset vm-a --reset-type ForceRestart
```

## Sled BMCs

A blade in a real ORV3 sled is not started by whoever happens to be logged in;
it is started by its BMC. When `CNUAS_SLEDS` names a BMC for a VM, `cnuas`
stops shelling out to `cnuas-tools vm` for that VM and drives the sled's
Redfish `ComputerSystem.Reset` action instead. The BMC's `x86-power-control`
then toggles the power pins, and the bridge behind the QEMU GPIO model starts
or stops the blade. The result is the same blade, reached the way the hardware
would reach it, and the BMC's own view of power state stays truthful.

```bash
# bring up a sled BMC and its power bridge (see bmc/README.md)
./bmc/scripts/run-sled.sh

export CNUAS_SLEDS="vm-a=https://127.0.0.1:2444"
cnuas sled list                 # which VMs have a BMC, and where
cnuas sled power vm-a           # PowerState straight from Redfish
cnuas vm up vm-a                # -> ResetType On
cnuas vm reset vm-a             # -> ResetType ForceRestart
cnuas vm down vm-a              # -> ResetType GracefulShutdown
cnuas vm down vm-a --force      # -> ResetType ForceOff
```

The responses carry `"via": "sled-bmc"` so it is never ambiguous which path
was taken, and `cnuas vm status` reports the managing BMC in `sled_bmc`. VMs
that are not named in `CNUAS_SLEDS` keep using `cnuas-tools vm` unchanged, so
this is opt-in per VM.

The matching REST endpoints are `GET /api/v1/sled`,
`GET /api/v1/sled/{name}/power` and `POST /api/v1/vm/{name}/reset`.

## REST API

```bash
cnuas api --host 0.0.0.0 --port 8080
# then browse http://<host>:8080/docs
curl http://<host>:8080/health
curl http://<host>:8080/api/v1/switch/ports
```

## Configuration

All settings are environment-driven (see `cnuas/config.py`):

| Variable | Default | Meaning |
|---|---|---|
| `CNUAS_RUN_DIR` | `/var/run/cnuas` | Switch run dir (holds `mgmt.sock`) |
| `CNUASLINK_RUN_DIR` | `/var/run/cnuaslink` | CnuasLink run dir |
| `CNUAS_SWITCH_SOCKET` | `$CNUAS_RUN_DIR/mgmt.sock` | Switch mgmt socket |
| `CNUAS_CNUASLINK_SOCKET` | `$CNUASLINK_RUN_DIR/mgmt.sock` | CnuasLink mgmt socket |
| `CNUAS_GPU_SYSFS` | `/sys/class/cnuasgpu` | CnuasGPU sysfs root |
| `CNUAS_NIC_SYSFS` | `/sys/class/infiniband` | RDMA sysfs root |
| `CNUAS_DATA_DIR` | XDG data home | VM state root |
| `CNUAS_SLEDS` | *(empty)* | `vm=url` pairs, comma separated, e.g. `vm-a=https://127.0.0.1:2444` |
| `CNUAS_SLED_USER` / `CNUAS_SLED_PASSWORD` | `root` / `0penBmc` | Redfish credentials |
| `CNUAS_SLED_VERIFY_TLS` | `0` | Verify the BMC's certificate (off by default: OpenBMC ships a self-signed one) |
| `CNUAS_API_HOST` / `CNUAS_API_PORT` | `0.0.0.0` / `8080` | REST bind |

When a backend is not present on the current host (for example on a developer
workstation without the daemons running), read commands degrade gracefully and
state-changing commands return a clear `503 unavailable` error.
