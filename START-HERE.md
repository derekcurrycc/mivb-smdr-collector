# MiVB SMDR Collector: start here

Call history and reporting for MiVoice Business, built from the call records (SMDR) that MiVB already produces.

```
MiVB ──TCP 1752──► Collector ──► Web page (search, reports, CSV)     [feature: web]
                       │
                       └──HTTPS──► Customer's Google Sheet            [feature: sheets]
```

## Choose how to deploy
| Option | Best for | Guide |
|---|---|---|
| **Docker container (recommended)** | Any Linux host with Docker. Run `bash setup.sh`, answer the questions, and the acceptance tests run automatically. | `docker/README.md` |
| **Linux appliance** | A small Ubuntu or Rocky Linux VM. A guided installer asks the questions. | `linux/README-Linux.md` |

Both run the same program and give the same results.

## If the customer wants the Google Sheet
Make the customer's copy of the **MiVB Call Log template** first, and note its **/exec URL**: see `google-sheets/SETUP.md`. The setup wizard generates the shared secret.

## Every site needs
1. **MiVB programming:** SMDR Options form, plus SMDR – External/Internal = Yes in the Class of Service for trunks and stations.
2. **The MiVB IP address and time zone.**
3. **Optional, but recommended:** the voicemail pilot and port numbers, so missed calls and voicemail are reported correctly.

## What's in this folder
| Folder | Contents |
|---|---|
| `docker/` | **setup.sh** (setup wizard), Dockerfile, compose.yaml, env.example, the program |
| `linux/` | install.sh, uninstall.sh, service files (run with `sudo bash ./install.sh`) |
| `google-sheets/` | Code.gs (the template's Apps Script) and the sheet setup guide |
| `CHANGELOG.md` | What changed in each version |
| `mivb_smdr.py` | The program itself, for reference or advanced use |
| `REFERENCE.md` | Technical reference: SMDR fields, how calls are classified, all commands |

This is a field-built tool, not a Mitel-supported product. Test it on the customer's MiVB release before relying on it.
