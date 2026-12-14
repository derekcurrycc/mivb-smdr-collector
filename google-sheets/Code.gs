/**
 * MiVB call log - Google Apps Script web app
 *
 * Receives batches of calls straight from the MiVB SMDR collector (Docker container or
 * Linux appliance) and appends one row per call. Replies {"ok": true} only after writing,
 * so the collector keeps calls queued until they are really in the sheet.
 *
 * Setup (no code editing needed): in the sheet use the "MiVB Call Log" menu
 *   1. Prepare this sheet      - creates the formatted Calls tab and a Read Me tab
 *   2. Set shared secret       - must match SHEETS_SECRET in the collector's .env
 *   3. Deploy: Extensions > Apps Script > Deploy > New deployment > Web app
 *      (Execute as: Me, Who has access: Anyone) and copy the /exec URL.
 * After changing this file: Deploy > Manage deployments > Edit > Version: New version.
 */

// Optional fallback. Normally leave empty and use MiVB Call Log > Set shared secret,
// which stores the secret in the script's properties (not visible in the code).
const SHARED_SECRET = '';

// true  = one tab per month ("Calls 2026-12"), keeps each tab small
// false = everything in one "Calls" tab
const MONTHLY_TABS = false;
const TAB_NAME = 'Calls';
const TEST_TAB = 'Calls';          // test calls (smdr test-sheets) land here; marked TEST RECORD in Notes

// How many recent rows to check for duplicates (resent batches are skipped).
const DEDUPE_ROWS = 5000;

// Look and feel
const HEADER_BG = '#0072CE';      // blue header row
const HEADER_FG = '#FFFFFF';
const BAND_1 = '#FFFFFF';
const BAND_2 = '#F3F3F3';         // alternating row shade

// [heading, field in the collector's JSON, kind, width px]
//   kind: date | time | dur | num | text | wrap
const COLUMNS = [
  ['Date', 'call_start', 'date', 95],
  ['Time', 'call_start', 'time', 95],
  ['Direction', 'direction', 'text', 85],
  ['From', 'from', 'text', 120],
  ['Dialed', 'dialed', 'text', 90],
  ['Ended at', 'ended_at', 'text', 90],
  ['Outcome', 'outcome', 'text', 175],
  ['Missed ext', 'missed_extension', 'text', 90],
  ['Duration', 'duration_sec', 'dur', 80],
  ['Ring (s)', 'ring_sec', 'num', 85],
  ['Caller ID', 'caller_id', 'text', 120],
  ['DNIS', 'dnis', 'text', 90],
  ['Trunk', 'trunk', 'text', 70],
  ['Transfer', 'transfer', 'text', 150],
  ['Third party', 'third_party', 'text', 90],
  ['Account code', 'account_code', 'text', 125],
  ['Notes', 'notes', 'wrap', 300],
  ['System ID', 'system_id', 'text', 100],
  ['Call ID', 'call_id', 'text', 90],
  ['Source', 'source_host', 'text', 120],
  ['Record ID', 'record_id', 'num', 100],
  ['Logged at', '_logged_at', 'logged', 145],
  ['Call key', 'uid', 'text', 170],   // unique per call; used to skip duplicates
];

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const body = JSON.parse(e.postData.contents);
    const secret = getSecret();
    if (!secret) return reply({ ok: false, error: 'no shared secret set in the sheet (MiVB Call Log > Set shared secret)' });
    if (body.secret !== secret) return reply({ ok: false, error: 'bad secret' });
    if (body.action === 'remove_demo') return reply({ ok: true, removed: removeDemoRowsFrom(SpreadsheetApp.getActiveSpreadsheet()) });
    const rows = body.calls || body.rows || [];
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const now = new Date();

    // Group rows by destination tab
    const byTab = {};
    rows.forEach(function (r) {
      let tab = TAB_NAME;
      if (body.test) tab = TEST_TAB;
      else if (MONTHLY_TABS && r.call_date) tab = TAB_NAME + ' ' + String(r.call_date).substring(0, 7);
      (byTab[tab] = byTab[tab] || []).push(r);
    });

    let written = 0, skipped = 0;
    Object.keys(byTab).forEach(function (tab) {
      const sheet = getSheet(ss, tab);
      const seen = recentKeys(sheet);
      const values = [];
      byTab[tab].forEach(function (r) {
        const key = callKey(r.uid, r.source_host, r.record_id);
        if (!body.test && seen.has(key)) { skipped++; return; }
        seen.add(key);
        values.push(COLUMNS.map(function (c) { return cellValue(r, c, now); }));
      });
      if (values.length) {
        const start = sheet.getLastRow() + 1;
        if (start + values.length - 1 > sheet.getMaxRows()) {
          // insert inside the formatted area so banding, filter and formats extend to the new rows
          sheet.insertRowsBefore(sheet.getMaxRows(), values.length + 500);
        }
        sheet.getRange(start, 1, values.length, COLUMNS.length).setValues(values);
        written += values.length;
      }
    });
    return reply({ ok: true, written: written, skipped_duplicates: skipped });
  } catch (err) {
    return reply({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}

function doGet() {
  return ContentService.createTextOutput('MiVB call log endpoint is running.' +
    (getSecret() ? '' : ' WARNING: no shared secret set yet (MiVB Call Log > Set shared secret).'));
}

// ---------------------------------------------------------------- setup menu
function getSecret() {
  return PropertiesService.getScriptProperties().getProperty('SHARED_SECRET') || SHARED_SECRET;
}

function onOpen() {
  SpreadsheetApp.getUi().createMenu('MiVB Call Log')
    .addItem('1. Prepare this sheet', 'prepareSheet')
    .addItem('2. Set shared secret...', 'setSecret')
    .addItem('3. How to deploy (get the /exec URL)', 'showDeployHelp')
    .addSeparator()
    .addItem('Check setup', 'checkSetup')
    .addItem('Re-apply formatting', 'formatAllTabs')
    .addItem('Remove demo rows', 'removeDemoRows')
    .addToUi();
}

function setSecret() {
  const ui = SpreadsheetApp.getUi();
  const r = ui.prompt('Set shared secret',
    'Paste the same value as SHEETS_SECRET in the collector (setup.sh can generate one).\n' +
    'At least 16 characters.', ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK) return;
  const v = r.getResponseText().trim();
  if (v.length < 16) { ui.alert('Not saved: the secret must be at least 16 characters.'); return; }
  PropertiesService.getScriptProperties().setProperty('SHARED_SECRET', v);
  ui.alert('Shared secret saved. It takes effect immediately - no redeploy needed.');
}

function prepareSheet() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  getSheet(ss, TAB_NAME);
  let rm = ss.getSheetByName('Read Me');
  if (!rm) rm = ss.insertSheet('Read Me');
  rm.clear();
  const lines = [
    ['MiVB Call Log - setup'],
    [''],
    ['1. MiVB Call Log > Set shared secret: paste the same secret as SHEETS_SECRET in the collector.'],
    ['2. Extensions > Apps Script > Deploy > New deployment > type Web app.'],
    ['   Execute as: Me.  Who has access: Anyone.  Deploy, authorize, copy the Web app URL (ends in /exec).'],
    ['3. Give the /exec URL to the collector setup (SHEETS_URL). Then run: docker compose exec mivb-smdr smdr test-sheets'],
    ['4. Calls appear on the Calls tab within about a minute of each call ending.'],
    [''],
    ['Calls tab: sort or filter with the buttons in the blue header. Test rows say TEST RECORD in Notes.'],
    ['Do not rename the Calls tab or reorder its columns.'],
  ];
  rm.getRange(1, 1, lines.length, 1).setValues(lines);
  rm.getRange(1, 1).setFontSize(14).setFontWeight('bold').setFontColor(HEADER_BG);
  rm.setColumnWidth(1, 900);
  ss.setActiveSheet(ss.getSheetByName(TAB_NAME));
  SpreadsheetApp.getUi().alert('Sheet prepared: "Calls" and "Read Me" tabs are ready.\nNext: MiVB Call Log > Set shared secret.');
}

function showDeployHelp() {
  SpreadsheetApp.getUi().alert('Deploy as a web app',
    '1. Extensions > Apps Script\n' +
    '2. Deploy > New deployment\n' +
    '3. Gear icon next to "Select type" > Web app\n' +
    '4. Execute as: Me    Who has access: Anyone\n' +
    '5. Deploy > Authorize access > choose account > Advanced > Go to ... > Allow\n' +
    '6. Copy the Web app URL (ends in /exec) - this is SHEETS_URL for the collector.\n\n' +
    'Also set the project time zone to the MiVB time zone: Apps Script > Project Settings (gear) > Time zone.',
    SpreadsheetApp.getUi().ButtonSet.OK);
}

function checkSetup() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const msgs = [];
  msgs.push((getSecret() ? 'OK' : 'MISSING') + '  Shared secret');
  msgs.push((ss.getSheetByName(TAB_NAME) ? 'OK' : 'MISSING') + '  "' + TAB_NAME + '" tab (use Prepare this sheet)');
  msgs.push('Time zone of this script: ' + Session.getScriptTimeZone() + '  (should match the MiVB)');
  msgs.push('Web app URL: see Extensions > Apps Script > Deploy > Manage deployments');
  SpreadsheetApp.getUi().alert('MiVB Call Log - setup check', msgs.join('\n'), SpreadsheetApp.getUi().ButtonSet.OK);
}

// Convert one field to what goes in the cell. Dates/times/durations are real values so they sort.
function cellValue(r, c, now) {
  const field = c[1], kind = c[2];
  if (kind === 'logged') return now;
  const v = r[field];
  if (v === null || v === undefined || v === '') return '';
  const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(String(v));
  if (kind === 'date') return m ? new Date(+m[1], +m[2] - 1, +m[3]) : v;
  if (kind === 'time') return m ? (+m[4] * 3600 + +m[5] * 60 + +m[6]) / 86400 : v;  // fraction of a day
  if (kind === 'dur') return Number(v) / 86400;
  if (kind === 'num') return Number(v);
  return String(v);
}

function getSheet(ss, name) {
  let sheet = ss.getSheetByName(name);
  if (!sheet) {
    sheet = ss.insertSheet(name);
    formatTab(sheet);
  } else {
    addMissingColumns(sheet);
  }
  return sheet;
}

// Sheets made by an older version of this script get any new columns (e.g. Call key) added on the right.
function addMissingColumns(sheet) {
  const n = COLUMNS.length;
  if (sheet.getMaxColumns() < n) sheet.insertColumnsAfter(sheet.getMaxColumns(), n - sheet.getMaxColumns());
  const head = sheet.getRange(1, 1, 1, n).getValues()[0];
  for (let i = 0; i < n; i++) {
    if (head[i] === '' || head[i] === null) {
      sheet.getRange(1, i + 1).setValue(COLUMNS[i][0]).setBackground(HEADER_BG).setFontColor(HEADER_FG)
        .setFontWeight('bold').setHorizontalAlignment('center').setVerticalAlignment('middle');
      sheet.setColumnWidth(i + 1, COLUMNS[i][3]);
      sheet.getRange(2, i + 1, Math.max(1, sheet.getMaxRows() - 1), 1).setNumberFormat('@').setHorizontalAlignment('center');
    }
  }
}

// Duplicate key: the collector's permanent call key, or Source:Record ID for rows from older versions.
function callKey(uid, source, recordId) {
  return uid ? 'k:' + uid : (source || '') + ':' + recordId;
}

// Header, column formats, filter (sort) buttons, banding and outcome colors.
function formatTab(sheet) {
  const n = COLUMNS.length;
  const header = sheet.getRange(1, 1, 1, n);
  header.setValues([COLUMNS.map(function (c) { return c[0]; })])
    .setBackground(HEADER_BG).setFontColor(HEADER_FG).setFontWeight('bold')
    .setHorizontalAlignment('center').setVerticalAlignment('middle');
  sheet.setRowHeight(1, 32);
  sheet.setFrozenRows(1);

  const rows = sheet.getMaxRows() - 1;
  COLUMNS.forEach(function (c, i) {
    const col = sheet.getRange(2, i + 1, rows, 1);
    sheet.setColumnWidth(i + 1, c[3]);
    switch (c[2]) {
      case 'date': col.setNumberFormat('mm-dd-yyyy').setHorizontalAlignment('center'); break;
      case 'time': col.setNumberFormat('h:mm:ss AM/PM').setHorizontalAlignment('center'); break;
      case 'dur': col.setNumberFormat('[h]:mm:ss').setHorizontalAlignment('center'); break;
      case 'num': col.setNumberFormat('0').setHorizontalAlignment('center'); break;
      case 'logged': col.setNumberFormat('mm-dd-yyyy h:mm:ss AM/PM').setHorizontalAlignment('center'); break;
      case 'wrap': col.setNumberFormat('@').setWrap(true); break;
      default: col.setNumberFormat('@').setHorizontalAlignment('center');  // text keeps leading 0 / +
    }
  });
  sheet.getRange(2, 1, rows, n).setVerticalAlignment('top');

  // Alternating row colors over whole columns so new rows are banded too
  sheet.getBandings().forEach(function (b) { b.remove(); });
  const band = sheet.getRange(1, 1, sheet.getMaxRows(), n)
    .applyRowBanding(SpreadsheetApp.BandingTheme.LIGHT_GREY, true, false);
  band.setHeaderRowColor(HEADER_BG).setFirstRowColor(BAND_1).setSecondRowColor(BAND_2);

  // Sort / filter buttons on every header
  if (sheet.getFilter()) sheet.getFilter().remove();
  sheet.getRange(1, 1, sheet.getMaxRows(), n).createFilter();

  // Outcome colors
  const outcomeCol = colIndex('outcome');
  const oc = sheet.getRange(2, outcomeCol, rows, 1);
  const rule = function (text, bg, fg) {
    return SpreadsheetApp.newConditionalFormatRule().whenTextContains(text)
      .setBackground(bg).setFontColor(fg).setRanges([oc]).build();
  };
  sheet.setConditionalFormatRules([
    rule('forwarded to voicemail', '#FDE8E8', '#9B1C1C'),
    rule('no answer', '#FDE8E8', '#9B1C1C'),
    rule('busy', '#FDE8E8', '#9B1C1C'),
    rule('do not disturb', '#FDE8E8', '#9B1C1C'),
    rule('voicemail', '#FFF4DD', '#8A5A00'),
    rule('answered', '#E7F6EC', '#1E6B3A'),
  ]);

  // Remove the default empty "Sheet1" if it is still there
  const ss = sheet.getParent();
  const s1 = ss.getSheetByName('Sheet1');
  if (s1 && s1.getLastRow() === 0 && ss.getSheets().length > 1) ss.deleteSheet(s1);
}

// Run this once from the editor (select formatAllTabs > Run) to restyle existing call tabs.
function formatAllTabs() {
  SpreadsheetApp.getActiveSpreadsheet().getSheets().forEach(function (s) {
    const n = s.getName();
    if (n === TEST_TAB || n.indexOf(TAB_NAME) === 0) formatTab(s);
  });
}

// Keys of the most recent rows, used to skip resent calls.
function recentKeys(sheet) {
  const keys = new Set();
  const last = sheet.getLastRow();
  if (last < 2) return keys;
  const srcCol = colIndex('source_host'), idCol = colIndex('record_id'), uidCol = colIndex('uid');
  const start = Math.max(2, last - DEDUPE_ROWS + 1);
  const n = last - start + 1;
  const src = sheet.getRange(start, srcCol, n, 1).getValues();
  const ids = sheet.getRange(start, idCol, n, 1).getValues();
  const uids = sheet.getRange(start, uidCol, n, 1).getValues();
  for (let i = 0; i < n; i++) keys.add(callKey(uids[i][0], src[i][0], ids[i][0]));
  return keys;
}

function colIndex(field) {
  for (let i = 0; i < COLUMNS.length; i++) if (COLUMNS[i][1] === field) return i + 1;
  throw new Error('column not found: ' + field);
}

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

// ---------------------------------------------------------------- demo rows
// "smdr demo" adds sample calls with Source = demo. "smdr demo --remove" (or the menu) deletes them.
function removeDemoRowsFrom(ss) {
  const srcCol = COLUMNS.findIndex(function (c) { return c[1] === 'source_host'; }) + 1;
  let removed = 0;
  ss.getSheets().forEach(function (sheet) {
    if (sheet.getName().indexOf(TAB_NAME) !== 0) return;
    const last = sheet.getLastRow();
    if (last < 2) return;
    const vals = sheet.getRange(2, srcCol, last - 1, 1).getValues();
    // delete from the bottom up, in runs of neighbouring rows
    let i = vals.length - 1;
    while (i >= 0) {
      if (String(vals[i][0]) !== 'demo') { i--; continue; }
      let j = i;
      while (j - 1 >= 0 && String(vals[j - 1][0]) === 'demo') j--;
      sheet.deleteRows(j + 2, i - j + 1);
      removed += i - j + 1;
      i = j - 1;
    }
  });
  return removed;
}

function removeDemoRows() {
  const ui = SpreadsheetApp.getUi();
  const r = ui.alert('Remove demo rows',
    'Delete every row whose Source is "demo" (sample calls added with smdr demo)?', ui.ButtonSet.YES_NO);
  if (r !== ui.Button.YES) return;
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const n = removeDemoRowsFrom(SpreadsheetApp.getActiveSpreadsheet());
    ui.alert('Removed ' + n + ' demo row(s).');
  } finally {
    lock.releaseLock();
  }
}
