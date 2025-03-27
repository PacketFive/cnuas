# Host power control for the Cnuas compute sled.
#
# x86-power-control is the OpenBMC service that owns an x86 host's power state
# machine. It is the right one for a Cnuas sled: the managed host is an x86-64
# QEMU guest, and the BMC reaches it the way a DC-SCM BMC reaches a
# motherboard, by pulsing a power button line and reading power-good back.
#
# The config below names only the four lines the sled has. Everything else the
# upstream Intel reference config lists is deliberately absent:
#
#   * SIO_ONCONTROL, SIO_POWER_GOOD and SIO_S5 are omitted, which makes
#     x86-power-control disable SIO support. A blade has no Super I/O.
#   * POWER_BUTTON, RESET_BUTTON and ID_BUTTON are omitted. Those are front
#     panel inputs; a sled's buttons are on the rack, not on the blade.
#   * NMI_OUT is omitted until the blade side can inject one.
#
# The line names match the gpio-line-names in
# recipes-kernel/linux/linux-aspeed/aspeed-bmc-cnuas-sled.dts, which is the
# contract between this service and cnuas-tools sledbmc on the host side.
#
# The timings differ from upstream because the other end of the pins is
# emulated. PowerPulseMs is 1000 rather than 200 because the host side samples
# the QEMU GPIO model roughly five times a second and a 200 ms pulse would
# often fall between samples. ForceOffPulseMs is 6000 rather than 15000, which
# is comfortably past the bridge's four second hard-off threshold without
# making an operator wait. PowerOKWatchdogMs is 60000 because starting an
# emulated blade takes far longer than sequencing a real board.

FILESEXTRAPATHS:prepend:cnuas-sled := "${THISDIR}/${PN}:"

SRC_URI:append:cnuas-sled = " file://power-config-host0.json"

do_install:append:cnuas-sled() {
    install -d ${D}${datadir}/${PN}
    install -m 0644 ${UNPACKDIR}/power-config-host0.json ${D}${datadir}/${PN}
}
