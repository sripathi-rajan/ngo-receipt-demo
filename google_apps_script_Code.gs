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

function getDonationsSheet(ss) {
  return ss.getSheetByName(DONATIONS_TAB) || ss.insertSheet(DONATIONS_TAB);
}

function getPillarsFromDonations(sheet) {
  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return ["General Corpus"];
  const values = sheet.getRange(2, 5, lastRow - 1, 1).getValues().flat();
  const pillars = [...new Set(values.map((v) => String(v).trim()).filter(v => v && v !== ""))];
  console.log("Pillars from donations:", pillars);
  return pillars.length ? pillars : ["General Corpus"];
}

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

  const donationsSheet = ss.getSheetByName(DONATIONS_TAB);
  const pillars = donationsSheet ? getPillarsFromDonations(donationsSheet) : ["General Corpus"];

  const rows = pillars.map((pillar, i) => {
    const r = 4 + i;
    return [
      pillar,
      `=SUMIF(${DONATIONS_TAB}!$E:$E,A${r},${DONATIONS_TAB}!$H:$H)`,
      `=COUNTIF(${DONATIONS_TAB}!$E:$E,A${r})`
    ];
  });
  sheet.getRange(4, 1, rows.length, 3).setValues(rows);

  const totalRow = 4 + pillars.length;
  sheet.getRange(totalRow, 1, 1, 3).setValues([[
    "Grand Total",
    `=SUM(${DONATIONS_TAB}!$H$2:$H)`,
    `=COUNTA(${DONATIONS_TAB}!$B$2:$B)`
  ]]).setFontWeight("bold");

  sheet.getRange(4, 2, pillars.length + 1, 1).setNumberFormat("#,##0.00");
  sheet.setColumnWidth(1, 260);
  sheet.setColumnWidth(2, 140);
  sheet.setColumnWidth(3, 140);

  const chart = sheet.newChart()
    .setChartType(Charts.ChartType.COLUMN)
    .addRange(sheet.getRange(3, 1, pillars.length + 1, 2))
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
  return buildSummarySheet(ss);
}

function setupTracker() {
  const ss = SpreadsheetApp.openById(SHEET_ID);
  ensureDonationsSheet(ss);
  buildSummarySheet(ss);
}

function rebuildSummary() {
  const ss = SpreadsheetApp.openById(SHEET_ID);
  buildSummarySheet(ss);
  console.log("Summary rebuilt successfully");
}

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  const expectedSecret = PropertiesService.getScriptProperties().getProperty("GAS_MAIL_SECRET") || "my_mail_secret_123";
  if (data.secret !== expectedSecret) {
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
  } catch (err) {
    console.error("doPost error:", err);
    console.error("Stack:", err.stack);
    return ContentService.createTextOutput("error: " + err.toString());
  } finally {
    lock.releaseLock();
  }
}

function authorizePermissions() {
  GmailApp.getUserLabels();
  DriveApp.getRootFolder();
  DriveApp.createFolder("test_permissions_check");
  const testFolder = DriveApp.getFoldersByName("test_permissions_check");
  if (testFolder.hasNext()) {
    testFolder.next().setTrashed(true);
  }
  setupTracker();
}

function testDoPost() {
  try {
    const ss = SpreadsheetApp.openById(SHEET_ID);
    console.log("Sheet opened successfully");

    const sheet = ensureDonationsSheet(ss);
    console.log("Donations sheet ensured");

    sheet.appendRow([
      new Date(),
      "pay_test_123",
      "Test Devotee",
      "sripathi@student.tce.edu",
      "Goshalai Support",
      "Test description",
      "Test note",
      1000,
      "https://example.com/test.pdf"
    ]);
    console.log("Row appended successfully");

    buildSummarySheet(ss);
    console.log("Summary sheet built successfully");

    console.log("All tests passed!");
  } catch (err) {
    console.error("Test error:", err);
    console.error("Stack:", err.stack);
  }
}

function testGmailAndDrive() {
  try {
    console.log("Testing Gmail labels...");
    getOrCreateLabel("Donations");
    const pillarLabel = getOrCreateLabel("Donations/Goshalai Support");
    console.log("Gmail labels created:", pillarLabel.getName());

    console.log("Testing Drive folders...");
    const folder = getOrCreateSubfolder(ROOT_DRIVE_FOLDER, "Goshalai Support");
    console.log("Drive folder created:", folder.getName());

    console.log("Creating test PDF blob...");
    const pdfBlob = Utilities.newBlob("Test PDF content", "application/pdf", "test_receipt.pdf");
    console.log("PDF blob created");

    console.log("Saving to Drive...");
    const savedFile = folder.createFile(pdfBlob);
    console.log("File saved:", savedFile.getName(), savedFile.getUrl());

    console.log("All Gmail/Drive tests passed!");
  } catch (err) {
    console.error("Gmail/Drive test error:", err);
    console.error("Stack:", err.stack);
  }
}
