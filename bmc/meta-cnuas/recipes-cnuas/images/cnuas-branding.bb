SUMMARY = "Cnuas branding for the OpenBMC Redfish and Manager identity"
DESCRIPTION = "Sets the Cnuas asset tag, manager model, and firmware version \
string so Redfish and IPMI report Cnuas identity for teaching and firmware \
update demonstrations."
PR = "r1"

LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

inherit allarch

# TODO: install os-release / VERSION overrides and a Manager asset override so
# /redfish/v1/Managers/bmc reports a Cnuas model and version. This is the hook
# that makes firmware update lessons meaningful.
do_install() {
    :
}
