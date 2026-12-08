#!/usr/bin/env bash
# One-time setup on Ubuntu 20.04 (native, or WSL2 on Windows). Run from the project folder:
#     sudo bash scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run with sudo: sudo bash scripts/setup.sh" >&2
    exit 1
fi

# WSL1 has no real Linux kernel, so Open vSwitch and network namespaces cannot work there
if grep -qi microsoft /proc/version && ! grep -qi wsl2 /proc/version && [ ! -d /run/WSL ]; then
    echo "This looks like WSL1. Convert the distro to WSL2 first (in PowerShell: wsl --set-version <distro> 2)." >&2
    exit 1
fi

echo "==> System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
#   openvswitch-switch  virtual switches (OpenFlow 1.3)
#   iproute2            ip / tc: Mininet links, bandwidth and delay
#   iputils-ping        ping between hosts
#   iputils-tracepath   tracepath (the dashboard's Traceroute)
#   iperf3              throughput test
#   procps              ps / pgrep (the dashboard uses them to find processes)
#   python3-pip, python3-tk, xterm   pip, MiniEdit's window, MiniEdit host terminals
#   git, make, gcc      only needed to build Mininet 2.3.0 below
apt-get install -y openvswitch-switch iproute2 iputils-ping iputils-tracepath iperf3 procps \
                   python3-pip python3-tk xterm git make gcc

echo "==> Mininet"
if python3 -c 'import mininet.net' 2>/dev/null && command -v mn >/dev/null; then
    echo "Mininet already installed: $(mn --version 2>/dev/null)"
else
    # Tested with Mininet 2.3.0 built from source. (Ubuntu's apt package is the older 2.2.2.)
    tmp=$(mktemp -d)
    git clone --depth 1 --branch 2.3.0 https://github.com/mininet/mininet.git "$tmp/mininet"
    (cd "$tmp/mininet" && PYTHON=python3 util/install.sh -n)
    rm -rf "$tmp"
fi

echo "==> Python packages"
python3 -m pip install -r requirements.txt

echo "==> Starting Open vSwitch"
service openvswitch-switch start || true

echo "==> Checking kernel features"
missing=0
for m in openvswitch sch_netem sch_htb; do
    if [ -d "/sys/module/$m" ] || modprobe "$m" 2>/dev/null; then
        echo "  $m: ok"
    else
        echo "  $m: MISSING"; missing=1
    fi
done
[ -e /proc/self/ns/net ] && echo "  network namespaces: ok" || { echo "  network namespaces: MISSING"; missing=1; }
if [ "$missing" -ne 0 ]; then
    echo "Some kernel features are missing. On WSL, update the kernel (in PowerShell: wsl --update)." >&2
fi

echo
echo "Done. Start the dashboard with:  sudo python3 dashboard/app.py"
echo "Then open http://localhost:5000"
