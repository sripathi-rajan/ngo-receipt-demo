const SHEET_ID = "1gZEtw6bsKLpWB2bSsyiYe3loQgnDDr4GHH-uzM6aSpE";
const ROOT_DRIVE_FOLDER = "NGO Receipts";
const DONATIONS_TAB = "Donations";
const SUMMARY_TAB = "Summary";

const DONATION_HEADERS = [
  "Date",
  "Payment ID",
  "Donor Name",
  "Email",
  "Pillar",
  "Description",
  "Donor Note",
  "Amount",
  "Receipt PDF"
];

const PILLARS = [
  "General Corpus",
  "Yagna Support",
  "Goshalai Support",
  "Gnanam Series Classes Vedic",
  "Education Support",
  "Health Care",
  "Vedapatashala Support",
  "Marriage Support",
  "Destitute Women Empowerment",
  "Last Rites Support",
  "Dharma Samashti Upanayanam"
];

function getOrCreateLabel(name) {
  return GmailApp.getUserLabelByName(name) || GmailApp.createLabel(name);
}

function getOrCreateSubfolder(rootName, subName) {
  const roots = DriveApp.getFoldersByName(rootName);
  const root = roots.hasNext() ? roots.next() : DriveApp.createFolder(rootName);
  const subs = root.getFoldersByName(subName);
  return subs.hasNext() ? subs.next() : root.createFolder(subName);
}

function ensureDonationsSheet(ss) {
  const sheet = ss.getSheetByName(DONATIONS_TAB) || ss.insertSheet(DONATIONS_TAB);
  if (sheet.getLastRow() === 0) {
    sheet.appendRow(DONATION_HEADERS);
    sheet.getRange(1, 1, 1, DONATION_HEADERS.length).setFontWeight("bold");
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function buildSummarySheet(ss) {
  const sheet = ss.getSheetByName(SUMMARY_TAB) || ss.insertSheet(SUMMARY_TAB);
  sheet.clear();
  sheet.getCharts().forEach((chart) => sheet.removeChart(chart));

  sheet.getRange(1, 1).setValue("NGO Donation Tracker - Pillar-wise Summary").setFontWeight("bold").setFontSize(14);
  sheet.getRange(3, 1, 1, 3).setValues([["Pillar", "Total Amount", "Donation Count"]]).setFontWeight("bold");

  const rows = PILLARS.map((pillar, i) => {
    const r = 4 + i;
    return [
      pillar,
      `=SUMIF(${DONATIONS_TAB}!$E:$E,A${r},${DONATIONS_TAB}!$H:$H)`,
      `=COUNTIF(${DONATIONS_TAB}!$E:$E,A${r})`
    ];
  });
  sheet.getRange(4, 1, rows.length, 3).setValues(rows);

  const totalRow = 4 + PILLARS.length;
  sheet.getRange(totalRow, 1, 1, 3).setValues([[
    "Grand Total",
    `=SUM(${DONATIONS_TAB}!$H$2:$H)`,
    `=COUNTA(${DONATIONS_TAB}!$B$2:$B)`
  ]]).setFontWeight("bold");

  sheet.getRange(4, 2, PILLARS.length + 1, 1).setNumberFormat("#,##0.00");
  sheet.setColumnWidth(1, 260);
  sheet.setColumnWidth(2, 140);
  sheet.setColumnWidth(3, 140);

  const chart = sheet.newChart()
    .setChartType(Charts.ChartType.COLUMN)
    .addRange(sheet.getRange(3, 1, PILLARS.length + 1, 2))
    .setPosition(3, 5, 0, 0)
    .setOption("title", "Donation Amount by Pillar")
    .setOption("legend", { position: "none" })
    .setOption("width", 640)
    .setOption("height", 360)
    .build();
  sheet.insertChart(chart);

  return sheet;
}

function ensureSummarySheet(ss) {
  const existing = ss.getSheetByName(SUMMARY_TAB);
  if (existing && existing.getLastRow() > 0 && existing.getCharts().length > 0) {
    return existing;
  }
  return buildSummarySheet(ss);
}

function setupTracker() {
  const ss = SpreadsheetApp.openById(SHEET_ID);
  ensureDonationsSheet(ss);
  buildSummarySheet(ss);
}

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  if (data.secret !== "my_mail_secret_123") {
    return ContentService.createTextOutput("unauthorized");
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const cache = CacheService.getScriptCache();
    const dedupeKey = data.payment_id ? "pay_" + data.payment_id : "";
    if (dedupeKey && cache.get(dedupeKey)) {
      return ContentService.createTextOutput("ok");
    }

    const pillar = (data.pillar || "General Corpus").trim();
    const pdfBlob = Utilities.newBlob(
      Utilities.base64Decode(data.pdf_base64),
      "application/pdf",
      data.filename
    );

    const draft = GmailApp.createDraft(data.to, data.subject, data.body, {
      name: "NGO Receipts",
      attachments: [pdfBlob]
    });
    const sentMsg = draft.send();

    getOrCreateLabel("Donations");
    const pillarLabel = getOrCreateLabel("Donations/" + pillar);
    sentMsg.getThread().addLabel(pillarLabel);

    const folder = getOrCreateSubfolder(ROOT_DRIVE_FOLDER, pillar);
    const savedFile = folder.createFile(pdfBlob);

    const ss = SpreadsheetApp.openById(SHEET_ID);
    const sheet = ensureDonationsSheet(ss);
    sheet.appendRow([
      new Date(),
      data.payment_id || "",
      data.donor_name || "",
      data.to || "",
      pillar,
      data.description || "",
      data.donor_note || "",
      Number(data.amount || 0),
      savedFile.getUrl()
    ]);
    ensureSummarySheet(ss);

    if (dedupeKey) cache.put(dedupeKey, "done", 21600);
    return ContentService.createTextOutput("ok");
  } finally {
    lock.releaseLock();
  }
}

function authorizePermissions() {
  GmailApp.getUserLabels();
  DriveApp.getRootFolder();
  setupTracker();
}
