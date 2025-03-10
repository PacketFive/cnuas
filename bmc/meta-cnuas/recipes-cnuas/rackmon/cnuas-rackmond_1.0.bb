SUMMARY = "Modbus RTU master for the Cnuas ORv3 power shelf"
DESCRIPTION = "cnuas-rackmond sweeps the six power supplies and six battery \
backup units on the shelf's RS-485 segment and publishes the readings on \
D-Bus as xyz.openbmc_project.Sensor.Value objects, so bmcweb serves them \
over Redfish. cnuas-rackmon is the operator CLI that queries the daemon \
directly over its UNIX socket."
HOMEPAGE = "https://github.com/PacketFive/cnuas"

LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

inherit systemd

# Nothing is listed as a runtime dependency. The daemon speaks the D-Bus wire
# protocol directly rather than through sd-bus, so a bus daemon is all it
# needs, and every OpenBMC image already has one. Naming "dbus" explicitly is
# worse than saying nothing: OpenBMC runs dbus-broker, opkg resolves the name
# to the reference dbus-1 implementation instead, and the two conflict, so the
# rootfs fails to assemble.

# The source is fetched from the layer rather than from git. bmc/rmc is a
# sibling of this layer in the same repository, so the tree bitbake needs is
# already on disk next to the recipe that builds it, and reaching for
# github.com to get a copy of it only introduces ways to fail: the repository
# is private, so an anonymous fetch 404s, and a pinned SRCREV silently builds
# yesterday's daemon against today's device tree. A file:// directory is
# checksummed by bitbake, so editing the daemon rebuilds it, which is the
# behaviour anyone working on both halves at once expects.
FILESEXTRAPATHS:prepend := "${THISDIR}/../../..:"
SRC_URI = "file://rmc"

S = "${UNPACKDIR}/rmc"

# The daemon's own build directory must not come along: it holds host objects
# from "make test" runs, and make would happily link them into a target binary.
do_configure:prepend() {
    rm -rf ${S}/build
}

SYSTEMD_SERVICE:${PN} = "cnuas-rackmond.service"

# The unit declares Conflicts=obmc-console@ttyS5.service, because a console
# server holding that port consumes the satellites' replies. Enabling the
# service is what displaces it on a machine whose UART6 is an RS-485 segment,
# which is the whole reason this machine exists.
SYSTEMD_AUTO_ENABLE:${PN} = "enable"

do_compile() {
    oe_runmake host
}

do_install() {
    oe_runmake install DESTDIR=${D} prefix=${prefix} bindir=${bindir} \
        systemd_system_unitdir=${systemd_system_unitdir}
}

# The unit tests need no serial port and no simulator, but a cross build
# produces target binaries that cannot run on the build host, so they are not
# wired into do_compile. Run "make test" in the source tree.
