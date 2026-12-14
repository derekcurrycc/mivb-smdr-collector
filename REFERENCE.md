# MiVB SMDR Call History Collector

A small, free collector that gives a MiVoice Business system call history and call reports. It works by reading the controller's SMDR (Station Message Detail Recording) stream.

- Connects to the MiVB controller on TCP port **1752**. The controller acts as the server and this script is the client.
- Saves every raw record to a daily log file, which serves as the audit trail and can be re-parsed later.
- Parses each record into a SQLite database: date and time, direction, calling and called party, trunk, duration, time to answer, unanswered calls, transfers, account codes, ANI/DNIS and Call IDs.
- Produces a **CSV export** and an **HTML call report** with totals, calls by day and hour, per-extension inbound, missed and outbound counts, trunk usage and call detail.
- Reconnects on its own if the link drops, and can collect from several controllers or cluster elements at once.
- Needs only Python 3.8+. There are no extra packages to install.

The field positions come from the MiVB System Administration Tool help topics *SMDR – Summary of Fields Tables* and *SMDR Extended Reporting*. It supports the Standard, Extended Digit Length, Extended Reporting Level 1 and Level 1+2 layouts, with or without Extended Time to Answer and Meter Pulses.

---

## 1. Program the MiVB

### SMDR Options form
In System Administration Tool, open the **SMDR Options** form (the forms list has a search box) and set these values:

| Option | Recommended | Why |
|---|---|---|
| Report Incoming Calls | Yes | Inbound call history |
| Report Outgoing Calls | Yes | Outbound call history |
| Report Internal Calls | Yes (optional) | Station-to-station calls. Expect a lot more volume |
| Extended Digit Length | Yes | Allows 7-digit extensions and 4-digit trunk numbers |
| Twenty-Four Hour Time Reporting | Yes | Avoids 12-hour am/pm ambiguity. Set `clock = 24` |
| ANI/DNIS/ISDN/CLASS Number Delivery Reporting | Yes | Adds caller ID (ANI) and dialed number (DNIS) on inbound calls |
| Standardized Network OLI | Yes | Required for Call IDs |
| Standardized Call ID Format | Yes | Adds Call ID, Sequence and Associated Call ID so transfer legs can be tied together |
| System Identification | e.g. 001 | Identifies the node in a cluster |
| SMDR Extended Reporting Level 1 / Level 2 | Optional | Level 1 adds 20-digit ANI and the LDN. Level 2 adds start time to the second, hot desk and location. Level 1 requires Extended Digit Length, Extended Time to Answer and OLI |
| Report Meter Pulses | No | Not used in North America. If set to Yes, set `meter_pulses = yes` |

**Changing any option on this form changes the record layout.** After you change one, re-run the `parse` check described in section 3.

### Class of Service Options form
Nothing is logged until COS allows it. For a record to be generated, **both the trunk and the station** must have it enabled.

- **SMDR – External** = Yes on the COS of the trunks **and** the stations.
- **SMDR – Internal** = Yes on the station COS, if you want internal calls.

### Network
- The PC that runs the collector needs to reach the controller on TCP port 1752.
- The SMDR stream is plain text and has no authentication. Keep port 1752 limited to the collector's IP, either with a firewall or ACL or by keeping the collector on the voice/management VLAN.
- If the customer already runs a call accounting app, contact center reporting or another collector on port 1752, test that both can connect before you rely on it.

---

## 2. Install on a Windows PC or server

1. Install Python 3 from python.org and tick **Add python.exe to PATH**.
2. Create a folder such as `C:\MiVB-SMDR` and copy `mivb_smdr.py` into it.
3. Open a command prompt in that folder and run:
   ```
   python mivb_smdr.py init
   ```
   This creates `mivb_smdr.ini`. Edit `hosts =` to hold the controller IP. For a cluster, list each element separated by commas. Set `data_dir`, for example `C:\MiVB-SMDR\data`.

---

## 3. Test it

**Check the connection.** Run the command below and then make an external test call:
```
python mivb_smdr.py rawtest
```
A record should appear after the call hangs up, along with the layout the script detected. If nothing appears, the first thing to check is the SMDR – External setting on the trunk's COS.

**Check the layout.** Paste one real record, in quotes, and confirm every field lands where you expect:
```
python mivb_smdr.py parse " 12/10 14:14  00:08:29 2001   96135952122               A T012 ..."
```
The output shows a column ruler and each parsed field. With `layout = auto` the script detects the Standard, Extended, ER1 and ER2 layouts. You still have to set **Extended Time to Answer** and **Meter Pulses** in the ini file so they match the controller.

---

## 4. Run it full time

```
python mivb_smdr.py collect
```

To keep it running unattended, use **Task Scheduler** and create a task with these settings:
- Trigger: **At startup**
- Action: `python.exe` with arguments `C:\MiVB-SMDR\mivb_smdr.py collect -c C:\MiVB-SMDR\mivb_smdr.ini` and *Start in* set to `C:\MiVB-SMDR`
- **Run whether user is logged on or not**, and in Settings, **If the task fails, restart every 1 minute**

If you prefer a true Windows service, NSSM (nssm.cc) works with the same command line.

The controller keeps only a limited buffer, so the collector needs to stay connected. The log warns you if no records arrive for `idle_warning_minutes`.

### Files written to `data_dir`
| File | Contents |
|---|---|
| `smdr.sqlite` | Parsed call database, one row per SMDR record |
| `raw/smdr-<host>-<date>.log` | Every record exactly as received, with a timestamp |
| `collector.log` | Connect, disconnect and warning messages |

---

## 5. Pull call history and reports

```
python mivb_smdr.py report --from 2026-12-01 --to 2026-12-31 --title "Customer Name"
python mivb_smdr.py report --extension 2001 --from 2026-12-01 --to 2026-12-31
python mivb_smdr.py export --from 2026-12-01 --to 2026-12-31 -o december_calls.csv
```

Without `--from` and `--to`, both commands cover the last 7 days. The CSV opens directly in Excel. If you change the layout setting, you can rebuild or backfill the database from the raw logs:

```
python mivb_smdr.py import data\raw\*.log
```

Rows that are already in the database are skipped.

The database is ordinary SQLite, so Power BI, Excel (via ODBC) or DB Browser for SQLite can also read it directly.

---

## How records are interpreted

- **Voicemail.** Put the voicemail pilot and port numbers in the `[voicemail]` section of the config, for example `pilots = 4400` and `ports = 4401-4416`. Calls answered by voicemail are then labelled as voicemail instead of looking like an ordinary answered call. A call that rang an extension and then went to voicemail counts as a **missed call** for that extension. The Digits Dialed path (for example `5104 4400`) shows which extension was tried first.
- **Outcomes.** Every call gets one of these: answered, no answer, busy, do not disturb, forwarded to voicemail, voicemail, voicemail (own mailbox), or forwarded to another extension.

- **Direction.** A call is *inbound* when the calling party is a trunk (`Tnnn` = CO trunk, `Xnnn` = non-CO or IP trunk), *outbound* when the called party is a trunk, *internal* when neither is a trunk, and *tandem* when both are trunks.
- **Unanswered.** Time to Answer shows `***` or `****`, or the Call Completion Status is B (busy), E (caller error), or O, D, S or U (internal unanswered calls with Extended Reporting).
- **Year.** SMDR records carry only month and day, so the script takes the year from the time the record was received. A call from 12/31 that is received on 1/1 is still dated in the previous year.
- **Transfers and conferences.** These create more than one record. With Standardized Call ID Format turned on, records from the same call share a `call_id` and are numbered by `call_seq` (A, B, C...). `assoc_call_id` links related calls together.
- **Clock malfunction.** If the controller reports `CLOCK MALFUNCTION`, the script writes a warning to the log.

## Limits

- This is call **detail** reporting, not call recording, and it is not a contact center product. It has no real-time wallboards, ACD agent states or call costing.
- Records arrive only when a call ends, so calls in progress are not shown.
- It is a community or field tool, not a Mitel-supported product. Test it on the customer's software release and options before you rely on it for billing.

## If the customer needs a supported product instead
- **MiVoice Analytics.** Mitel's reporting and call accounting product. Check the current price book for MiVB licensing.
- **Mitel Performance Analytics (MPA).** Includes scheduled or on-demand SMDR collection for MiVB, along with monitoring and backups.
- **Tollring iCall Suite.** Cloud analytics and recording for MiVB, listed in Mitel's app gallery. It connects through MiXML.
- Third-party call accounting tools that accept MiVB SMDR on port 1752, such as Metropolis or Aggsoft PBX Data Logger.
