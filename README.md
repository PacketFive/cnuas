# Cnuas

Cnuas is a locally deployable, software-emulated Open Rack v3 AI/HPC
platform and hyperscale data center facility twin. It combines guest-visible
RDMA and accelerator devices, independent network and accelerator fabrics,
OpenBMC-based rack management, executable PSU and BBU firmware over RS-485,
deterministic virtual time, and a telemetry-coupled OpenUSD facility model.

## Documentation

- Project site: <https://cnuas.io>
- Documentation: <https://cnuas.io/docs/>
- Architecture and project overview: [`docs/index.md`](docs/index.md)
- Validation matrix: [`docs/Cnuas_Validation_Matrix.md`](docs/Cnuas_Validation_Matrix.md)
- System requirements: [`docs/guides/Cnuas_System_Requirements.md`](docs/guides/Cnuas_System_Requirements.md)

Unavailable devices or laboratories are reported as explicit gates rather
than converted into passing results. The supplied timing profile is analytic
and uncalibrated and is not a physical-performance claim.

## License

The superproject is licensed under the [Apache License 2.0](LICENSE).
Materialized components use additional open-source licences; see
[`LICENSES.md`](LICENSES.md) and the SPDX identifier in each source file.
