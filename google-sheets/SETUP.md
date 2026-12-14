# Google Sheet call log: setup

The collector writes every call straight into a Google Sheet that belongs to the customer (or the partner). Setup takes about 5 minutes, and nothing needs editing in code.

```
MiVB (SMDR) → collector (Docker) → Apps Script web app → Google Sheet
```

## For partners: set up a customer's sheet
1. Open the **MiVB Call Log template** link from the partner SharePoint and click **Make a copy**. Save the copy in the Google account that should own the call log, and name it, for example, **"<Customer> – MiVB Call Log"**.
2. In the copy, use the **MiVB Call Log** menu. It's in the **spreadsheet's** menu bar, at the end after **Help**, not in the Apps Script editor. It can take a few seconds to appear after the sheet opens; reload the page if it doesn't. **Never type the secret into the code.** The menu stores it safely, and it takes effect without a redeploy.
   1. **1. Prepare this sheet.** The first time, Google asks you to authorize the script: choose the account, then **Advanced**, then **Go to … (unsafe)**, then **Allow**. This creates the **Calls** and **Read Me** tabs.
   2. **2. Set shared secret…** Paste the secret the collector setup wizard shows (choose **G** in the wizard to generate one) and click **OK**. Use a new secret for each customer.
3. **Set the time zone:** **Extensions > Apps Script**, then the **gear icon** (Project Settings), then **Time zone**. Choose the MiVB's time zone.
4. **Deploy:** in Apps Script, **Deploy > New deployment**, then the gear next to **Select type**, then **Web app**:
   - **Execute as:** Me
   - **Who has access:** Anyone

   Click **Deploy** and copy the **Web app URL**, which ends in `/exec`. Give that URL to the collector setup wizard.
5. **Check:** open the URL in a browser. It should say **"MiVB call log endpoint is running."** Then **MiVB Call Log > Check setup** should show **OK** for the secret and the Calls tab.

The wizard's acceptance test then writes one **TEST RECORD** row to the **Calls** tab.

## For Mitel: build the template (once per version)
1. Create a blank Google Sheet named **"MiVB Call Log (template)"**.
2. **Extensions > Apps Script.** Paste all of **`Code.gs`** from this folder and save. Name the project **"MiVB Call Log Script"**.
3. Back in the sheet, reload, then choose **MiVB Call Log > 1. Prepare this sheet**. **Don't** set a secret or deploy the template.
4. **Share > General access: Anyone with the link (Viewer).**
5. Take the sheet's link and change the end from `/edit…` to **`/copy`**, for example `https://docs.google.com/spreadsheets/d/<ID>/copy`. Put that link in the partner SharePoint. Anyone who opens it gets a **Make a copy** button, and the script comes with the copy.

## What the sheet looks like
- **One tab, "Calls".** New calls are added at the bottom.
- **Sortable and filterable columns:**
  - Date, Time, Direction, From, Dialed, Ended at, Outcome, Missed ext
  - Duration, Ring (s), Caller ID, DNIS, Trunk, Transfer, Third party
  - Account code, Notes, System ID, Call ID, Source, Record ID, Logged at, Call key
- **Color-coded outcomes:** green for answered, amber for voicemail, red for no answer, forwarded to voicemail, busy or DND.
- **No duplicates:** each call has a permanent **Call key**, so a resent call is skipped, even after the collector is reinstalled.
- **Delivery is confirmed:** a call is only marked as sent once the sheet confirms it wrote the row.

## The MiVB Call Log menu
| Item | Use |
|---|---|
| 1. Prepare this sheet | Creates or formats the Calls and Read Me tabs |
| 2. Set shared secret | Stores the secret, which must match `SHEETS_SECRET` in the collector. It takes effect immediately. |
| 3. How to deploy | Step-by-step reminder for getting the `/exec` URL |
| Check setup | Shows whether the secret and the Calls tab are set, and the script's time zone |
| Re-apply formatting | Restores the header, filters and colors if they were changed |
| Remove demo rows | Deletes the sample calls added with `smdr demo` (rows whose Source is demo) |

## Changing the script later
After editing `Code.gs`, publish it with **Deploy > Manage deployments**, then **✏️**, then **Version: New version**, then **Deploy**. The URL stays the same. The secret is kept, because it's stored in the script's settings, not in the code.

**Size:** a Google Sheet holds about 10 million cells, which at 23 columns is roughly 430,000 calls. For a very busy site, start a new sheet each year, or set `MONTHLY_TABS = true` near the top of the script.
