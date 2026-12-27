# Run the bridge on Linux

The Python bridge runs on the Linux computer near the printer. Your iPhone opens
its web page over Wi-Fi. The Linux computer handles printing directly over
Bluetooth, independently of the vendor app or cloud services. It needs a Bluetooth LE adapter and BlueZ 5.55+.
Python 3.11+ is required. Internet access is needed to install dependencies with
either pip or uv, then printing works locally.

## First start (Ubuntu / Debian)

Clone the private standalone repository at `~/nelko-local-bridge` using your
GitHub SSH access:

```sh
sudo apt-get update
sudo apt-get install -y git bluez python3-venv iproute2 fonts-dejavu-core
git clone git@github.com:kumarvimal/nelko-local-bridge.git ~/nelko-local-bridge
cd ~/nelko-local-bridge
sudo systemctl enable --now bluetooth
```

From the checkout, install the application using one of these methods.

With **pip**:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
```

With **uv**:

```sh
uv venv .venv
uv pip install --python .venv/bin/python .
```

Then activate the environment and start the bridge:

```sh
source .venv/bin/activate
nelko-bridge start
```

Run the bridge as your normal user. On installations with Bluetooth disabled,
enable the adapter using `bluetoothctl power on`.

Stop the existing Mac bridge before connecting from Linux. Restart the P21 with
the Nelko app closed. Only one host should control the printer. Open the private
LAN link printed by the Linux bridge in Safari, then click **Connect**. Use **Find
printers** if a selection is needed. The Mac can now be off.

Clone/copy the source files, including `pyproject.toml` and the bundled assets, but leave
out `.venv` and any saved printer state. A Python environment must be installed for
the destination OS. macOS uses a machine-specific Bluetooth UUID; Linux finds
the printer by its Bluetooth address. The new host creates its own state and
private print link during the first start.

If the page cannot be reached from the phone, check that both devices are on the
same LAN and that the Linux firewall allows TCP port 8765 from that LAN. This
service is intended for your home network, without router port forwarding.

## Start at boot and keep running after SSH logout

After verifying the foreground start above, stop it with Ctrl-C, then install the
service as the same normal user:

```sh
nelko-bridge service install --linger
```

This writes a user service using the installed Python environment and user
configuration file, enables and restarts it, and enables user lingering with sudo. The static `linux/nelko-local-bridge.service` is also
provided as an example for the canonical `~/nelko-local-bridge` location.

Systemd runs the installed Python module directly, without a foreground Terminal
session or a runtime dependency on either installer. Lingering starts the user service manager at boot and keeps it alive
after logout. The computer must remain powered on and awake; the P21 must be on
and in Bluetooth range. The bridge reconnects when the next job arrives.

```sh
nelko-bridge service status
nelko-bridge service logs
nelko-bridge service restart
nelko-bridge service stop
systemctl --user disable --now nelko-local-bridge.service
```

The startup journal includes your private print link. After updating from GitHub,
activate `.venv` and reinstall with your chosen installer: `python -m pip install .`
or `uv pip install --python .venv/bin/python .`. Then run
`nelko-bridge service restart`. If upgrading
from the earlier stool-based service, first preserve `.local-state.json` as
`~/.config/nelko-local-bridge/state.json`, then run `nelko-bridge service install`
to replace the old `bridge.py` startup command. Source files and installed Python
packages remain local. See [README.md](README.md) for text and image printing. The bundled image and
its license are included in Git, so `nelko-bridge preview --sample` and the
web page's **Library** work without internet access after installation.

## Linux VM testing

A VM can test installation, rendering, HTTP endpoints, and systemd service
startup. The Mac's built-in Bluetooth radio is not exposed to the Lima VM used
for this project's test. A physical Bluetooth print from Linux requires a Linux
host with its own supported adapter (or a USB Bluetooth adapter passed into a VM
that supports that passthrough). Software checks without an adapter do not prove
the Linux Bluetooth print path.

Verified in an Ubuntu 24.04 ARM64 VM with Python 3.12.3 and BlueZ 5.72: clean
dependency installation, unit/integration checks, HTTP page and preview, request
authentication, and automatic service startup after reboot. The VM exposes no
Bluetooth controller and lacks the Bluetooth kernel module, so physical printing
from Linux remains to be verified on a host with a supported adapter. The Mac
Bluetooth path has been tested with a clear physical label.

Backend documentation: [Bleak on Linux](https://bleak.readthedocs.io/en/latest/backends/linux.html).
Background services: [systemd user lingering](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html).
