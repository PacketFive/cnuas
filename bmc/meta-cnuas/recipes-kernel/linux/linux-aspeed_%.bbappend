# The Cnuas device trees are carried here rather than in the kernel layer so
# that meta-cnuas is self contained: adding this one layer to bblayers.conf is
# enough to build a Cnuas machine. They are written to be upstreamable to
# arch/arm/boot/dts/aspeed/ as they stand, at which point the machine conf can
# point at the in-tree name and this append can go away.

FILESEXTRAPATHS:prepend := "${THISDIR}/${PN}:"

SRC_URI:append:cnuas-rmc = " file://aspeed-bmc-cnuas-rmc.dts"

# The device tree has to be in the kernel source tree and listed in its
# Makefile before do_compile runs. do_patch is the last task that may touch
# ${S}, so the copy happens there.
do_patch:append:cnuas-rmc() {
    install -m 0644 ${UNPACKDIR}/aspeed-bmc-cnuas-rmc.dts \
        ${S}/arch/arm/boot/dts/aspeed/aspeed-bmc-cnuas-rmc.dts
    echo 'dtb-$(CONFIG_ARCH_ASPEED) += aspeed-bmc-cnuas-rmc.dtb' >> \
        ${S}/arch/arm/boot/dts/aspeed/Makefile
}

SRC_URI:append:cnuas-sled = " file://aspeed-bmc-cnuas-sled.dts"

do_patch:append:cnuas-sled() {
    install -m 0644 ${UNPACKDIR}/aspeed-bmc-cnuas-sled.dts \
        ${S}/arch/arm/boot/dts/aspeed/aspeed-bmc-cnuas-sled.dts
    echo 'dtb-$(CONFIG_ARCH_ASPEED) += aspeed-bmc-cnuas-sled.dtb' >> \
        ${S}/arch/arm/boot/dts/aspeed/Makefile
}

SRC_URI:append:cnuas-tor = " file://aspeed-bmc-cnuas-tor.dts"

do_patch:append:cnuas-tor() {
    install -m 0644 ${UNPACKDIR}/aspeed-bmc-cnuas-tor.dts \
        ${S}/arch/arm/boot/dts/aspeed/aspeed-bmc-cnuas-tor.dts
    echo 'dtb-$(CONFIG_ARCH_ASPEED) += aspeed-bmc-cnuas-tor.dtb' >> \
        ${S}/arch/arm/boot/dts/aspeed/Makefile
}
