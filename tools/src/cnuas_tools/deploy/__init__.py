"""Deployment subsystem.

Two-tier model (see docs/Cnuas_Deployment.md):

  * Tier 1 (bundle): one GitHub Release on ``PacketFive/cnuas`` carrying
    every .deb + the golden qcow2 + the cnuas-tools wheel, all built
    against the same kernel + qemu submodule SHAs. ``cnuas-tools
    deploy install`` (no args) installs the lot.

  * Tier 2 (component): each component repo (CnuasNIC, CnuasGPU, CnuasSwitch,
    CnuasLink) ships its own Release with just its .deb(s) plus a
    ``compat.json`` declaring the kernel + qemu + minimum Cnuas version
    it's compatible with. ``cnuas-tools deploy install --component
    cnuasnic`` pulls that.

The kernel + golden image always come from a Cnuas Release; the
component installer refuses to proceed if the running kernel doesn't
match what the component was built against.
"""
