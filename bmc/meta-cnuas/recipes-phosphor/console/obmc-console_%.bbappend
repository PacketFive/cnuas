# Serial over LAN for the Cnuas compute sled.
#
# The upstream default publishes ttyVUART0, an LPC virtual UART. That is right
# for a BMC soldered next to an x86 chipset, and wrong here: a Cnuas blade is a
# QEMU guest whose serial port is a host-side chardev, and the sled BMC meets
# it on a plain UART. aspeed-bmc-cnuas-sled.dts enables uart1 for exactly that,
# and aspeed-g6.dtsi aliases serial0 to uart1, so Linux calls it ttyS0.
#
# On the QEMU side the mapping is the mirror image. aspeed_connect_serial_hds_
# to_uarts() gives serial_hd(0) to the machine's chosen console UART, which on
# an AST2600 is UART5, and hands the remaining chardevs to UART1 upwards. So
# run-sled.sh's first -serial is the BMC's own console and its second, the UNIX
# socket the blade connects to, lands on UART1.
#
# There is therefore no lpc-address and no sirq in the config: there is no LPC
# bus to put them on.
#
# console-id is "default" rather than upstream's "host". The image ships no
# client.2200.conf, so the obmc-console-client that obmc-console-ssh runs as a
# forced command asks for the console it compiles in, which is "default", and
# bmcweb's legacy /console0 websocket route maps to the same name. Naming it
# "host" leaves both of those refusing the connection.

FILESEXTRAPATHS:prepend:cnuas-sled := "${THISDIR}/${PN}:"

SRC_URI:append:cnuas-sled = " file://server.ttyS0.conf"
