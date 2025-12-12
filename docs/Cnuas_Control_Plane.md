# Cnuas Control Plane Reference

This document is the complete reference for managing the Cnuas Virtual Switch. It covers the three management interfaces, the **JSON Management Socket API** (the authoritative interface), the **CLI** (`cnuas-cli`), and the **Web UI** (`cnuas-webui`), plus all configuration parameters, commands, and operational procedures.

> **Relationship:** Both the CLI and Web UI are clients of the management socket API. They do not contain any switching logic, they translate user actions into JSON commands and display responses.

---

## 1. Management Socket API

### 1.1 Connection Details

| Parameter | Value |
|---|---|
| **Socket type** | UNIX domain socket, `SOCK_STREAM` |
| **Default path** | `/var/run/cnuas/mgmt.sock` |
| **Protocol** | Newline-delimited JSON (one JSON object per `\n`-terminated line) |
| **Pattern** | Synchronous request-response |
| **Concurrency** | Multiple clients may connect simultaneously; each request is processed atomically by the single-threaded event loop |

### 1.2 Request Format

Every request is a single JSON object with a `cmd` field and command-specific parameters:

```json
{"cmd": "<command_name>", "param1": "value1", "param2": "value2"}\n
```

### 1.3 Response Format

Every response is a single JSON object. On success, it includes `"status": "ok"`. On error, it includes `"status": "error"` and an `"error"` message:

```json
// Success
{"status": "ok", ...response_data...}\n

// Error
{"status": "error", "error": "Invalid port number: 99"}\n
```

---

## 2. Port Management Commands

### 2.1 `port_status`, Query Port Status

Retrieve the current status, configuration, and counters for one or all ports.

**Request:**
```json
// Single port
{"cmd": "port_status", "port": 0}

// All ports (omit port parameter)
{"cmd": "port_status"}
```

**Response (single port):**
```json
{
    "status": "ok",
    "port": 0,
    "role": "FABRIC",
    "link_state": "UP",
    "mode": "AUTO",
    "mac": "02:00:00:00:00:01",
    "pfc_enabled": [false, false, false, true, true, false, false, false],
    "ecn": {
        "enabled": true,
        "marking_threshold": 32768,
        "marking_probability": 10
    },
    "ets": {
        "prio_to_tc": [0, 0, 0, 3, 3, 0, 0, 7],
        "tc_bandwidth": [50, 0, 0, 50, 0, 0, 0, 0],
        "tc_tsa": ["ets", "strict", "strict", "ets", "strict", "strict", "strict", "strict"]
    },
    "stats": {
        "rx_frames": 15432,
        "tx_frames": 15100,
        "rx_bytes": 4523100,
        "tx_bytes": 4418000,
        "rx_drops": 3,
        "tx_drops": 0,
        "pfc_pause_sent": 12,
        "pfc_pause_received": 8,
        "ecn_marked": 42,
        "classify_errors": 0
    }
}
```

**Response (all ports):**
```json
{
    "status": "ok",
    "ports": [
        {"port": 0, "role": "FABRIC", "link_state": "UP", "mode": "AUTO", ...},
        {"port": 1, "role": "FABRIC", "link_state": "DOWN", "mode": "AUTO", ...},
        ...
        {"port": 8, "role": "UPLINK", "link_state": "UP", "mode": "STRICT_ETH", ...},
        {"port": 9, "role": "CONSOLE", "link_state": "UP", "mode": null, ...}
    ]
}
```

**CLI equivalent:**
```bash
cnuas-cli port status          # All ports
cnuas-cli port status 0        # Single port
cnuas-cli port status --json   # Machine-readable output
```

**Web UI equivalent:**
```
GET /api/ports          → All ports
GET /api/ports/0        → Single port
```

---

### 2.2 `set_port_mode`, Set Port Operating Mode

Configure how a fabric port classifies incoming frames.

**Request:**
```json
{"cmd": "set_port_mode", "port": 0, "mode": "STRICT_ETH"}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `port` | integer | Yes | 0, 7 | Fabric port number (uplink/console ports cannot be changed) |
| `mode` | string | Yes | `STRICT_ETH`, `STRICT_IB`, `AUTO` | Frame classification mode |

**Constraints:**
- Port 8 (UPLINK) is always `STRICT_ETH`, attempting to change it returns an error
- Port 9 (CONSOLE) has no data-plane mode, attempting to change it returns an error

**Response:**
```json
{"status": "ok", "port": 0, "mode": "STRICT_ETH"}
```

**CLI equivalent:**
```bash
cnuas-cli port set-mode 0 STRICT_ETH
cnuas-cli port set-mode 2 AUTO
cnuas-cli port set-mode 5 STRICT_IB
```

**Web UI equivalent:**
```
PUT /api/ports/0/mode
Body: {"mode": "STRICT_ETH"}
```

---

### 2.3 `set_link_state`, Administratively Set Link State

Bring a port administratively up or down. This is independent of whether an endpoint is physically connected.

**Request:**
```json
{"cmd": "set_link_state", "port": 0, "state": "DOWN"}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `port` | integer | Yes | 0, 8 | Port number (console port excluded) |
| `state` | string | Yes | `UP`, `DOWN` | Administrative link state |

**Side effects of `DOWN`:**
- All frames to/from this port are dropped
- FDB entries learned on this port are flushed
- PFC state is reset for this port
- The connected endpoint is **not** disconnected, when set back to `UP`, traffic resumes

**Response:**
```json
{"status": "ok", "port": 0, "link_state": "DOWN"}
```

**CLI equivalent:**
```bash
cnuas-cli port link-down 0
cnuas-cli port link-up 0
```

**Web UI equivalent:**
```
PUT /api/ports/0/link
Body: {"state": "DOWN"}
```

---

## 3. DCB Configuration Commands

### 3.1 `set_pfc`, Configure Priority Flow Control

Enable or disable PFC on specific priorities for a fabric port.

**Request:**
```json
{"cmd": "set_pfc", "port": 0, "priorities": [3, 4], "enabled": true}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `port` | integer | Yes | 0, 7 | Fabric port number |
| `priorities` | array[int] | Yes | 0, 7 | List of priority values to configure |
| `enabled` | boolean | Yes | `true`, `false` | Enable or disable PFC for these priorities |

**Constraints:**
- PFC is only supported on FABRIC ports (0, 7)
- Uplink port (8) does not support PFC, returns an error
- PFC priorities must be in range 0, 7

**Response:**
```json
{"status": "ok", "port": 0, "pfc_enabled": [false, false, false, true, true, false, false, false]}
```

**CLI equivalent:**
```bash
cnuas-cli pfc enable 0 --priorities 3,4
cnuas-cli pfc disable 0 --priorities 0,1,2,5,6,7
cnuas-cli pfc status 0
```

**Web UI equivalent:**
```
PUT /api/ports/0/pfc
Body: {"priorities": [3, 4], "enabled": true}

GET /api/ports/0/pfc
```

---

### 3.2 `set_ets`, Configure Enhanced Transmission Selection

Set the priority-to-TC mapping, bandwidth allocation, and scheduling algorithm per TC.

**Request:**
```json
{
    "cmd": "set_ets",
    "port": 0,
    "prio_to_tc": [0, 0, 0, 3, 3, 0, 0, 7],
    "tc_bandwidth": [50, 0, 0, 50, 0, 0, 0, 0],
    "tc_tsa": ["ets", "strict", "strict", "ets", "strict", "strict", "strict", "strict"]
}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `port` | integer | Yes | 0, 7 | Fabric port number |
| `prio_to_tc` | array[int] | Yes | 8 elements, each 0, 7 | Maps priority N → TC |
| `tc_bandwidth` | array[int] | Yes | 8 elements, must sum to 100 for ETS TCs | Bandwidth % per TC |
| `tc_tsa` | array[string] | Yes | 8 elements: `"ets"` or `"strict"` | Scheduling algorithm per TC |

**Validation rules:**
- `tc_bandwidth` values for TCs with `"strict"` TSA must be 0
- `tc_bandwidth` values for TCs with `"ets"` TSA must sum to 100
- All arrays must have exactly 8 elements

**Response:**
```json
{
    "status": "ok",
    "port": 0,
    "ets": {
        "prio_to_tc": [0, 0, 0, 3, 3, 0, 0, 7],
        "tc_bandwidth": [50, 0, 0, 50, 0, 0, 0, 0],
        "tc_tsa": ["ets", "strict", "strict", "ets", "strict", "strict", "strict", "strict"]
    }
}
```

**CLI equivalent:**
```bash
cnuas-cli ets set 0 \
    --prio-tc 0:0,1:0,2:0,3:3,4:3,5:0,6:0,7:7 \
    --tc-bw 0:50,3:50 \
    --tc-tsa 0:ets,3:ets,7:strict

cnuas-cli ets status 0
```

**Web UI equivalent:**
```
PUT /api/ports/0/ets
Body: {"prio_to_tc": [...], "tc_bandwidth": [...], "tc_tsa": [...]}

GET /api/ports/0/ets
```

---

### 3.3 `set_ecn`, Configure Explicit Congestion Notification

Enable ECN marking and set marking thresholds for a fabric port.

**Request:**
```json
{"cmd": "set_ecn", "port": 0, "enabled": true, "marking_threshold": 32768, "marking_probability": 10}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `port` | integer | Yes | 0, 7 | Fabric port number |
| `enabled` | boolean | Yes | `true`, `false` | Enable or disable ECN marking |
| `marking_threshold` | integer | Conditional | > 0 (bytes) | Queue depth at which marking begins (required when `enabled=true`) |
| `marking_probability` | integer | Conditional | 1, 100 (%) | Probability of marking when above threshold (required when `enabled=true`) |

**Response:**
```json
{
    "status": "ok",
    "port": 0,
    "ecn": {
        "enabled": true,
        "marking_threshold": 32768,
        "marking_probability": 10
    }
}
```

**CLI equivalent:**
```bash
cnuas-cli ecn set 0 --enable --threshold 32768 --probability 10
cnuas-cli ecn set 0 --disable
cnuas-cli ecn status 0
```

**Web UI equivalent:**
```
PUT /api/ports/0/ecn
Body: {"enabled": true, "marking_threshold": 32768, "marking_probability": 10}

GET /api/ports/0/ecn
```

---

## 4. Forwarding Table Commands

### 4.1 `fdb_add`, Add Static MAC FDB Entry

Add a static entry to the MAC forwarding database.

**Request:**
```json
{"cmd": "fdb_add", "mac": "02:00:00:00:00:01", "vlan": 100, "port": 0}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `mac` | string | Yes | `XX:XX:XX:XX:XX:XX` | MAC address |
| `vlan` | integer | Yes | 0, 4094 (0 = untagged) | VLAN ID |
| `port` | integer | Yes | 0, 8 | Egress port number |

**Response:**
```json
{"status": "ok", "mac": "02:00:00:00:00:01", "vlan": 100, "port": 0, "type": "static"}
```

**CLI equivalent:**
```bash
cnuas-cli fdb add --mac 02:00:00:00:00:01 --vlan 100 --port 0
```

**Web UI equivalent:**
```
POST /api/fdb
Body: {"mac": "02:00:00:00:00:01", "vlan": 100, "port": 0}
```

---

### 4.2 `fdb_del`, Delete MAC FDB Entry

Remove a MAC forwarding database entry (static or learned).

**Request:**
```json
{"cmd": "fdb_del", "mac": "02:00:00:00:00:01", "vlan": 100}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `mac` | string | Yes | `XX:XX:XX:XX:XX:XX` | MAC address |
| `vlan` | integer | Yes | 0, 4094 | VLAN ID |

**Response:**
```json
{"status": "ok", "mac": "02:00:00:00:00:01", "vlan": 100, "deleted": true}
```

**CLI equivalent:**
```bash
cnuas-cli fdb del --mac 02:00:00:00:00:01 --vlan 100
```

**Web UI equivalent:**
```
DELETE /api/fdb
Body: {"mac": "02:00:00:00:00:01", "vlan": 100}
```

---

### 4.3 `fdb_dump`, Dump MAC Forwarding Database

List all entries in the MAC forwarding database.

**Request:**
```json
{"cmd": "fdb_dump"}
```

**Response:**
```json
{
    "status": "ok",
    "entries": [
        {"mac": "02:00:00:00:00:01", "vlan": 100, "port": 0, "type": "static", "age": 0},
        {"mac": "02:00:00:00:00:02", "vlan": 100, "port": 1, "type": "learned", "age": 45},
        {"mac": "02:00:00:00:00:05", "vlan": 0,   "port": 3, "type": "learned", "age": 12}
    ],
    "count": 3
}
```

**Entry fields:**

| Field | Description |
|---|---|
| `type` | `"static"` (manually added) or `"learned"` (auto-discovered from source MAC) |
| `age` | Seconds since last seen (learned entries only; static entries always 0) |

**CLI equivalent:**
```bash
cnuas-cli fdb show
cnuas-cli fdb show --json
```

**CLI output (table format):**
```
MAC                VLAN  PORT  TYPE     AGE
─────────────────  ────  ────  ───────  ───
02:00:00:00:00:01  100   0     static   -
02:00:00:00:00:02  100   1     learned  45s
02:00:00:00:00:05  0     3     learned  12s

3 entries
```

**Web UI equivalent:**
```
GET /api/fdb
```

---

### 4.4 `lft_add`, Add IB LID Forwarding Table Entry

Add a static entry to the InfiniBand LID forwarding table.

**Request:**
```json
{"cmd": "lft_add", "dlid": 1, "port": 0}
```

**Parameters:**

| Parameter | Type | Required | Values | Description |
|---|---|---|---|---|
| `dlid` | integer | Yes | 1, 65535 | Destination LID |
| `port` | integer | Yes | 0, 7 | Egress fabric port number |

**Response:**
```json
{"status": "ok", "dlid": 1, "port": 0}
```

**CLI equivalent:**
```bash
cnuas-cli lft add --dlid 1 --port 0
```

**Web UI equivalent:**
```
POST /api/lft
Body: {"dlid": 1, "port": 0}
```

---

### 4.5 `lft_del`, Delete IB LFT Entry

**Request:**
```json
{"cmd": "lft_del", "dlid": 1}
```

**Response:**
```json
{"status": "ok", "dlid": 1, "deleted": true}
```

**CLI equivalent:**
```bash
cnuas-cli lft del --dlid 1
```

**Web UI equivalent:**
```
DELETE /api/lft
Body: {"dlid": 1}
```

---

### 4.6 `lft_dump`, Dump IB LID Forwarding Table

**Request:**
```json
{"cmd": "lft_dump"}
```

**Response:**
```json
{
    "status": "ok",
    "entries": [
        {"dlid": 1, "port": 0},
        {"dlid": 2, "port": 1},
        {"dlid": 10, "port": 6}
    ],
    "count": 3
}
```

**CLI equivalent:**
```bash
cnuas-cli lft show
```

**CLI output (table format):**
```
DLID  PORT
────  ────
1     0
2     1
10    6

3 entries
```

**Web UI equivalent:**
```
GET /api/lft
```

---

## 5. Telemetry Commands

### 5.1 `telemetry_dump`, Dump All Port Counters

Retrieve all telemetry counters for all ports in a single response.

**Request:**
```json
{"cmd": "telemetry_dump"}
```

**Response:**
```json
{
    "status": "ok",
    "ports": [
        {
            "port": 0, "role": "FABRIC",
            "rx_frames": 15432, "tx_frames": 15100,
            "rx_bytes": 4523100, "tx_bytes": 4418000,
            "rx_drops": 3, "tx_drops": 0,
            "pfc_pause_sent": 12, "pfc_pause_received": 8,
            "ecn_marked": 42, "classify_errors": 0,
            "queues": [
                {"priority": 0, "occupancy": 1024, "buffer_size": 65536},
                {"priority": 3, "occupancy": 48000, "buffer_size": 65536},
                ...
            ]
        },
        ...
    ],
    "fdb_entries": 42,
    "lft_entries": 8
}
```

**CLI equivalent:**
```bash
cnuas-cli telemetry show
cnuas-cli telemetry show --json
```

**Web UI equivalent:**
```
GET /api/telemetry
WebSocket /ws/telemetry    → Real-time streaming (polled every 1s)
```

---

### 5.2 `telemetry_clear`, Reset All Counters

Reset all port telemetry counters to zero.

**Request:**
```json
{"cmd": "telemetry_clear"}
```

**Response:**
```json
{"status": "ok", "cleared": true}
```

**CLI equivalent:**
```bash
cnuas-cli telemetry clear
```

**Web UI equivalent:**
```
POST /api/telemetry/clear
```

---

