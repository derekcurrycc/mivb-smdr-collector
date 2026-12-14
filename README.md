<img src="default-logo.png" alt="MiVB SMDR Collector" height="80">

# MiVB SMDR Collector

Call history and reporting for **MiVoice Business**, built from the call records (SMDR) the MiVB already produces.

- **Web page:** search calls by number, extension, date, direction and outcome; summary report; CSV download
- **Google Sheet:** every call written to the customer's own Google Sheet
- One year of history, missed-call and voicemail reporting, runs in a small Docker container

> This is a field-built tool provided to help Mitel partners. It is not a Mitel-supported product and is not covered by Mitel Technical Support. For help, contact your Mitel Sales Engineer.

## Install

On the customer's Linux host (Ubuntu or Rocky Linux), connect with SSH and run:

```bash
curl -fsSL https://raw.githubusercontent.com/derekcurrycc/mivb-smdr-collector/main/install.sh | bash
```

This downloads the latest release into `~/mivb-smdr` and starts the setup wizard. The wizard installs Docker if needed, asks seven questions, starts the collector and runs the acceptance tests.

Before you start, program the MiVB (SMDR Options, and SMDR External/Internal in the Class of Service) and, if the customer wants the Google Sheet, set up their copy of the MiVB Call Log template. The **Partner Deployment Guide** on the Mitel partner SharePoint covers every step.

## Update

Run the same command again. Your settings and call history are kept.

## Change settings

```bash
cd ~/mivb-smdr && bash setup.sh
```

## More

| File | Contents |
|---|---|
| [START-HERE.md](START-HERE.md) | One-page overview |
| [docker/README.md](docker/README.md) | Docker deployment and commands |
| [google-sheets/SETUP.md](google-sheets/SETUP.md) | Google Sheet setup |
| [REFERENCE.md](REFERENCE.md) | SMDR fields, call classification, all commands |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version |
| [linux/](linux/) | Alternative install without Docker |
