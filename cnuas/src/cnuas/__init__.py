"""Cnuas unified control plane.

Cnuas (Irish Gaeilge for "cluster") is the Cnuas Virtual AI HPC Infrastructure.
This package provides a single, end-to-end control surface for the whole
platform, the switch fabric (CnuasSwitch), the GPU fabric (CnuasLink), the RDMA NICs
(CnuasNIC), the GPUs (CnuasGPU), and the virtual machines, exposed both as the
``cnuas`` command-line tool and as the ``cnuas-api`` REST service.

The same service layer (:mod:`cnuas.service`) backs both front ends, so the CLI
and the REST API always expose an identical set of operations.
"""

__version__ = "0.1.0"
