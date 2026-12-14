# MiVB SMDR Collector: Docker deployment

The collector runs as one small container (about 15 MB RAM) on any Docker host that can reach the MiVB. It gives the customer two optional features:

- **web**: a call search page, reports and CSV export at `http://<host>:8080`
- **sheets**: every call written to the customer's own Google Sheet

You only edit **one file**, `.env`. No Python or coding is needed.

---

## What you need
| Item | Notes |
|---|---|
| A Docker host | Any Linux server or VM with Docker Engine and the Compose plugin. Windows or Mac with Docker Desktop also works, but Docker Desktop needs a paid subscription at larger companies. |
| Network | The host must reach the MiVB on **TCP 1752**. With Google Sheets, it also needs outbound **HTTPS** to `script.google.com`. |
| MiVB programming | SMDR turned on: see section 1 below |
| Google Sheet (sheets feature) | Set up from `google-sheets/SETUP.md`. You'll need the **web app URL** and the **shared secret**. |

Installing Docker on Ubuntu takes two commands: `curl -fsSL https://get.docker.com | sudo sh`, then `sudo usermod -aG docker $USER`. Then **log out and back in** (or reconnect SSH) so `docker` works without sudo. `newgrp` isn't available on newer Ubuntu releases.

---

## 1. Program the MiVB (once per system)
In System Administration Tool:
1. **SMDR Options** form:
   - Report Incoming Calls = Yes
   - Report Outgoing Calls = Yes
   - Report Internal Calls = Yes
   - Report Internal Unanswered Calls = Yes
   - Twenty-Four Hour Time Reporting = Yes (recommended)
2. **Class of Service Options** form, on the COS used by **trunks and stations**:
   - SMDR – External = Yes
   - SMDR – Internal = Yes

The collector works out the record layout (Standard, Extended or Extended Reporting) by itself.

## 2. Copy the files to the Docker host
Copy the `docker` folder from the package to the host, for example to `/opt/mivb-smdr`. Any folder works.

## 3. Run the setup wizard
```
cd /opt/mivb-smdr
bash setup.sh
```
The wizard:
- checks Docker, and offers to install it if it's missing
- asks for the details below, and **tests the connection to the MiVB** as you go
- writes the settings file `.env`, locked to your user
- builds and starts the container, and waits for it to be healthy
- runs the **acceptance tests:** MiVB connected, a test row written to the Google Sheet, and the web page answering

| Question | Example | Where to find it |
|---|---|---|
| MiVB IP address | `10.20.30.40` | The MiVB IP address (the one used for System Administration Tool). For a cluster, separate them with commas. |
| Time zone | `America/Chicago` | The MiVB's time zone |
| Customer name | `Acme Corp` | Shown as the page and report title. Leave it blank for "MiVoice Business". |
| Features | 1 = web page + Google Sheet | 2 = web page only, 3 = Google Sheet only |
| Web app URL | `https://script.google.com/macros/s/…/exec` | From the customer's Google Sheet (`google-sheets/SETUP.md`) |
| Shared secret | `G` (generate) | The wizard makes one and shows it before the Google test. Set the same value in the sheet with **MiVB Call Log > Set shared secret**, then press Enter in the wizard. |
| Web login and port | `admin`, `8080` | The password must be at least 8 characters. Any free port works. |
| Voicemail pilot and ports | `4400`, `4401-4416` | The voicemail hunt group pilot and its port extensions |

**Typing secrets and passwords:** when you paste a secret or type the web password, **nothing appears on screen**, not even dots. That's normal and keeps it hidden. Type or paste it and press Enter. If you make a mistake, press **Ctrl+U** to clear the line and start again.

When it finishes, complete the acceptance test: **make a test call, hang up, and check it appears** on the web page and in the sheet within about a minute.

**To change anything later,** run `bash setup.sh` again. Your current answers are the defaults (press Enter to keep them), and the call history is kept.

**The search page and reports always show the Mitel MiVB SMDR Collector logo.** The only branding you set is the customer name.

<details><summary>Manual setup without the wizard</summary>

```
cp env.example .env && chmod 600 .env && nano .env
docker compose up -d --build
docker compose exec mivb-smdr smdr status
docker compose exec mivb-smdr smdr test-sheets
```
`env.example` explains every setting.
</details>

## Everyday tasks
| Task | Command |
|---|---|
| Change a setting | `bash setup.sh` (or edit `.env`, then run `docker compose up -d`) |
| Health and status | `docker compose exec mivb-smdr smdr status` |
| Live log | `docker compose logs -f` |
| Google Sheets send queue | `docker compose exec mivb-smdr smdr queue` |
| Re-send calls to the sheet from a date | `docker compose exec mivb-smdr smdr queue --from 2026-12-01` (rows already in the sheet are skipped) |
| Add 10 sample calls (marked DEMO) to show the web page and sheet | `docker compose exec mivb-smdr smdr demo` |
| Remove the sample calls (web page and sheet) | `docker compose exec mivb-smdr smdr demo --remove` |
| HTML report | `docker compose exec mivb-smdr smdr report --from 2026-12-01 -o /data/report.html`, then `docker compose cp mivb-smdr:/data/report.html .` |
| CSV export | The **Download CSV** button on the search page |
| Stop / start | `docker compose stop` / `docker compose start` |
| Update to a new version | Copy the new files over the old ones (keep `.env`), then run `bash setup.sh` and press Enter through the questions |
| Remove completely | `docker compose down -v` (`-v` also deletes the stored call history, in the volume `mivb-smdr-data`) |

## How data is kept
- **Call history, send queue and raw SMDR logs** live in the Docker volume `mivb-smdr-data`. They survive restarts, updates and host reboots.
- **Retention:** entries older than **365 days** are deleted automatically. Change this with `RETENTION_DAYS`, where `0` keeps everything.
- **Google Sheets delivery is guaranteed:** a call is only marked as sent after the Apps Script confirms it wrote the row. If Google or the internet is down, calls wait in the queue and are retried, with no gaps in the sheet.

## Troubleshooting
| Symptom | Check |
|---|---|
| Status shows the MiVB **disconnected** | Can the host reach TCP 1752 on the MiVB? Test with `nc -vz <mivb-ip> 1752`. Is `MIVB_CONTROLLER` right? |
| Connected, but no calls appear | SMDR – External/Internal must be Yes in the COS of **both** the trunk and the station. Also check the SMDR Options form. |
| Times are off by hours | `TZ` doesn't match the MiVB's time zone |
| `test-sheets` says **bad secret** | `SHEETS_SECRET` doesn't match `SHARED_SECRET` in the Apps Script |
| `test-sheets` says **Google returned a web page** | The Apps Script deployment isn't set to **Who has access: Anyone**, or the URL isn't the `/exec` one |
| Sheet rows stop arriving after a script change | The Apps Script was edited but not redeployed. Use Deploy, then Manage deployments, then ✏️, then New version. |
| Search page won't load | `FEATURES` must include `web`. Check the host firewall for `WEB_PUBLISH_PORT`. |
