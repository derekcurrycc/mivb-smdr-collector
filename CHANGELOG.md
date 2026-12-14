# MiVB SMDR Collector – changelog

## 1.8.0
- Dark mode for the call search page and the summary report. Auto follows the viewer's device setting; a Theme switch (Auto / Light / Dark) at the top right of the search page lets each viewer choose, remembered in their browser.
- In dark mode the logo sits on a white tile so it stays readable; the logo itself is unchanged.
- Printing (and Save as PDF) always uses the light colors.

## 1.7.0
- New `smdr demo` command: adds 10 realistic sample calls (inbound, outbound, internal, missed, transfer, forwarded to voicemail) that ended in the last hour, marked "DEMO sample call" in Notes and "demo" as the Source. Shows the web page and Google Sheet working, and what live calls look like.
- `smdr demo --remove` deletes the sample calls from the call history and, with the updated sheet script, from the Google Sheet.
- Google Sheet script: new menu item MiVB Call Log > Remove demo rows; the web app accepts a remove-demo request from the collector.
- The setup wizard's final screen mentions the optional demo command.

## 1.6.2
- New one-line installer (`install.sh`) that downloads the latest release from GitHub and starts the wizard; running it again updates and keeps settings.
- Repository README; technical reference moved to REFERENCE.md.
- Example customer name in the setup wizard, env.example and README changed to a generic name ("Acme Corp").

## 1.6.1
- The setup wizard asks **G = generate a new secret, P = paste one** in plain view, instead of the hidden `new` keyword.
- The wizard and guide say that nothing shows on screen when typing a secret or password, and that **Ctrl+U** clears the line.
- Clearer instructions for where to set the secret: the spreadsheet's **MiVB Call Log** menu (after Help), never in the code.

## 1.6.0
- **Docker setup wizard** (`bash setup.sh`): checks or installs Docker, asks the questions, tests the MiVB connection, writes the settings, starts the container and runs the acceptance tests. Re-running it changes settings or updates the version while keeping data.
- **Google Sheet template menu** (MiVB Call Log): prepare the sheet, set the shared secret (stored in the script, so no code editing), check setup, re-apply formatting.
- Status refreshes every 5 seconds, so the web page and `smdr status` show the MiVB connection within seconds.
- Guides use `sudo bash ./install.sh` and `sudo bash ./uninstall.sh`.
- Load tested: a 6,000-call burst delivered to the sheet in one cycle, and a year of busy-site history (550k calls) searches in under a second.

## 1.5.6
- Fixed Docker project and volume names (`mivb-smdr`, `mivb-smdr-data`).
- `SITE_NAME` is blank by default, which gives the "MiVoice Business call search" title.
- "1 call today" wording.

## 1.5.5
- A permanent **Call key** for every call. A reinstalled or new collector can't collide with rows already in the sheet. The Apps Script adds the column to existing sheets.

## 1.5.4
- Google Sheets is updated every minute by default (`SEND_INTERVAL=1`, at most 60 sends an hour).

## 1.5.3
- Fixed Mitel MiVB SMDR Collector logo and color. The customer name is the only branding setting.

## 1.5.0
- Docker container. Sends **directly to Google Sheets** (Workflow Studio removed), and only marks calls as sent when the sheet confirms the write. 365-day retention, site name, status line, health check.

## 1.4 and earlier
- Linux installer (Ubuntu and Rocky), web search page, voicemail and outcome labelling, webhook sender, reports and CSV.
