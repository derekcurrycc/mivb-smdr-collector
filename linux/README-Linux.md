# MiVB SMDR Collector: Linux appliance

A small Linux VM or box next to the MiVB that collects SMDR call records from TCP port 1752. The collector is always installed. Choose one or both features:

| Feature | What it gives you | Footprint |
|---|---|---|
| **sheets** | Writes every call to the customer's Google Sheet (see `google-sheets/SETUP.md`). Nothing listens on the network. | Lightest: 1 service, about 15 MB RAM |
| **web** | Call search page, summary reports and CSV export on port 8080, behind a login | Adds a second service and port 8080 |

**Prefer containers?** See `docker/README.md` for the same thing as a Docker container.

**Supported:** Ubuntu 22.04+, Debian 12+, Rocky Linux / RHEL / AlmaLinux 8 and 9.
**Suggested VM:** 1 vCPU, 1 GB RAM, 10 GB disk.

We recommend a separate VM rather than installing on a Mitel appliance (MSL / MiVB / MBG). Third-party software on those may not be supported, and upgrades can remove it.

## Install
Copy the **MiVB SMDR Collector** folder to the box, then run:
```
cd "MiVB SMDR Collector/linux"
sudo bash ./install.sh
```
The installer:
- detects Ubuntu/Debian or Rocky/RHEL
- finds or installs Python 3.8+ (Rocky 8 gets python3.11)
- asks for the controller IP, the features and the voicemail numbers
- asks for the Google Apps Script URL and shared secret if you chose sheets
- asks for a web login if you chose web
- opens the firewall port when the web page is on (firewalld or ufw)

Unattended example, for scripting or a partner build sheet:
```
sudo bash ./install.sh -y --controller 192.168.100.133 --site-name 'Customer Name' --features sheets \
  --sheets-url 'https://script.google.com/macros/s/<id>/exec' \
  --sheets-secret '<SHARED_SECRET from the Apps Script>' --send-mode batch --interval 1 \
  --vm-pilots 4400 --vm-ports 4401-4416
```
Use `--features web,sheets` for both. Add `--web-user` and `--web-password` for the web login and `--web-port 8443` for a different port. `--site-name` sets the customer name shown as the page and report title.

**Re-running is safe.** It updates the program, keeps your settings, and changes only what you pass. For example, `sudo bash ./install.sh --features web,sheets` adds the web page to a sheets-only box, and `--features sheets` removes it again.

## What gets installed
| Item | Location |
|---|---|
| Program | `/opt/mivb-smdr/mivb_smdr.py` |
| Settings (holds secrets, readable by root and the service only) | `/etc/mivb-smdr/mivb_smdr.ini` |
| Database, send queue, raw SMDR logs | `/var/lib/mivb-smdr/` |
| Services | `mivb-smdr` (always) and `mivb-smdr-web` (web feature), running as the unprivileged user `mivb-smdr` |
| Shortcut command | `mivb-smdr <command>` (asks for sudo) |

## Check it
```
systemctl status mivb-smdr
journalctl -u mivb-smdr -f                # live log: look for "connected - waiting for SMDR records"
mivb-smdr rawtest                         # stop the service first; prints records as calls end
mivb-smdr status                          # MiVB link, calls today, Google Sheets queue
mivb-smdr test-sheets                     # sheets feature: writes one TEST RECORD row
mivb-smdr queue                           # pending / sent / skipped counts and the last error
mivb-smdr queue --from 2026-12-01         # (re)send calls already in the database
mivb-smdr report -o ~/report.html         # HTML report
mivb-smdr export -o ~/calls.csv           # CSV
```
To change settings: `sudo nano /etc/mivb-smdr/mivb_smdr.ini`, then `sudo systemctl restart mivb-smdr mivb-smdr-web`.

## Uninstall
```
sudo bash ./uninstall.sh            # removes the program and services, keeps data and settings
sudo bash ./uninstall.sh --purge    # removes everything
```
