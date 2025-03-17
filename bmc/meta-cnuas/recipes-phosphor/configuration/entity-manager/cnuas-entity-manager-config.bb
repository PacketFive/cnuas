SUMMARY = "Cnuas entity-manager hardware topology configurations"
DESCRIPTION = "Sensor and FRU topology for the Cnuas virtual OCP rack machines."
PR = "r1"

LICENSE = "Apache-2.0"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/Apache-2.0;md5=89aea4e17d99a7cacdbeed46a0096b10"

inherit allarch

SRC_URI = "file://cnuas-sled.json"

S = "${UNPACKDIR}"

do_install() {
    install -d ${D}${datadir}/entity-manager/configurations
    install -m 0644 ${S}/cnuas-sled.json \
        ${D}${datadir}/entity-manager/configurations/cnuas-sled.json
}

FILES:${PN} += "${datadir}/entity-manager/configurations"
