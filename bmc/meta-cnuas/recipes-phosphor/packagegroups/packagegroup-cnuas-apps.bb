SUMMARY = "OpenBMC for Cnuas - Applications"
DESCRIPTION = "The applications that make a Cnuas machine what it is."
PR = "r1"

# Machine architecture rather than allarch, and set before the inherit as the
# class requires, because the contents differ per machine: only the sled has a
# host to power. An allarch packagegroup has MACHINE dropped from OVERRIDES,
# so the :cnuas-sled appends below would silently do nothing.
PACKAGE_ARCH = "${MACHINE_ARCH}"

inherit packagegroup

PROVIDES = "${PACKAGES}"
PACKAGES = " \
        ${PN}-chassis \
        ${PN}-fans \
        ${PN}-flash \
        ${PN}-system \
        "

PROVIDES += "virtual/obmc-chassis-mgmt"
PROVIDES += "virtual/obmc-fan-mgmt"
PROVIDES += "virtual/obmc-flash-mgmt"
PROVIDES += "virtual/obmc-system-mgmt"

RPROVIDES:${PN}-chassis += "virtual-obmc-chassis-mgmt"
RPROVIDES:${PN}-fans += "virtual-obmc-fan-mgmt"
RPROVIDES:${PN}-flash += "virtual-obmc-flash-mgmt"
RPROVIDES:${PN}-system += "virtual-obmc-system-mgmt"

# Chassis management. On a sled that is the host power state machine, which is
# x86-power-control because the managed host is an x86-64 guest. The RMC and
# the switch BMC manage no host of their own, so they take the empty set.
SUMMARY:${PN}-chassis = "Cnuas chassis management"
RDEPENDS:${PN}-chassis = ""
RDEPENDS:${PN}-chassis:cnuas-sled = " \
        x86-power-control \
        obmc-host-failure-reboots \
        "

# Cnuas machines have no fans of their own to control. Rack thermal data
# arrives at the RMC over the power shelf buses instead.
SUMMARY:${PN}-fans = "Cnuas fan management"
RDEPENDS:${PN}-fans = ""

SUMMARY:${PN}-flash = "Cnuas flash management"
RDEPENDS:${PN}-flash = ""

SUMMARY:${PN}-system = "Cnuas system management"
RDEPENDS:${PN}-system = " \
        entity-manager \
        dbus-sensors \
        "
RDEPENDS:${PN}-system:cnuas-sled = " \
        entity-manager \
        dbus-sensors \
        cnuas-entity-manager-config \
        "
