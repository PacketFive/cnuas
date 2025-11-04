# Cnuas Lab — Vagrant
#
# Provisions a host VM with switch daemon, CLI, WebUI,
# then boots nested QEMU VMs with Cnuas vNICs.
#
# Usage:
#   vagrant up
#   vagrant ssh
#   # Inside: switch is running, VMs boot via scripts/boot-vm-612.sh

Vagrant.configure("2") do |config|
  config.vm.box = "ubuntu/noble64"
  config.vm.hostname = "cnuas-lab"

  config.vm.provider "libvirt" do |v|
    v.memory = 16384
    v.cpus = 8
    v.nested = true
    v.machine_type = "q35"
  end

  config.vm.provider "virtualbox" do |v|
    v.memory = 16384
    v.cpus = 8
    v.customize ["modifyvm", :id, "--nested-hw-virt", "on"]
  end

  config.vm.network "forwarded_port", guest: 3000, host: 3000
  config.vm.network "forwarded_port", guest: 8080, host: 8080

  config.vm.synced_folder ".", "/home/vagrant/cnuas"

  config.vm.provision "shell", inline: <<-SHELL
    set -e

    apt-get update -q
    apt-get install -y -q \
      build-essential libjansson-dev libcurl4-openssl-dev \
      python3-pip python3-venv python3-pytest \
      qemu-utils cloud-image-utils \
      libslirp-dev libglib2.0-dev libpixman-1-dev \
      ninja-build pkg-config bc bison flex libelf-dev libssl-dev \
      rdma-core libibverbs-dev ibverbs-utils perftest \
      nodejs npm

    # Install Bazel
    wget -q -O /usr/local/bin/bazel \
      https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64
    chmod +x /usr/local/bin/bazel

    # Python venv
    python3 -m venv /opt/pyvenv
    /opt/pyvenv/bin/pip install -q fastapi uvicorn typer rich pydantic pytest

    # Build switch
    cd /home/vagrant/cnuas
    ./build_and_test.sh

    # Start switch daemon
    mkdir -p /var/run/cnuas
    src/switch/build/cnuas-vswitchd --run-dir /var/run/cnuas --foreground --log-level info &
    sleep 1

    echo "============================================"
    echo " Cnuas Lab ready"
    echo " Switch:  running on /var/run/cnuas/"
    echo " WebUI:   http://localhost:3000 (after starting)"
    echo " CLI:     cnuas-cli --socket /var/run/cnuas/mgmt.sock port status"
    echo ""
    echo " To build kernel + QEMU + VMs:"
    echo "   cd ~/cnuas && scripts/e2e-test.sh"
    echo "============================================"
  SHELL
end
