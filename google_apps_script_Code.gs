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
  const pillars = [...new Set(values.map((v) => String(v).trim()).filter(Boolean))];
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
  setupTracker();
}

function testDoPost() {
  const testData = {
    secret: PropertiesService.getScriptProperties().getProperty("GAS_MAIL_SECRET") || "my_mail_secret_123",
    to: "sripathi@student.tce.edu",
    subject: "Test Receipt",
    body: "Test body",
    filename: "test_receipt.pdf",
    pdf_base64: "JVBERi0xLjQKJeLjz9MKMSAwIG9iago8PAovVHlwZSAvQ2F0YWxvZwovUGFnZXMgMiAwIFIKPj4KZW5kb2JqCjIgMCBvYmoKPDwKL1R5cGUgL1BhZ2VzCi9NZWRpYUJveCBbIDAgMCA1OTUuMjggODQxLjg5IF0KL0NvdW50IDEKL0tpZHMgWyAzIDAgUiBdCj4+CmVuZG9iagozIDAgb2JqCjw8Ci9UeXBlIC9QYWdlCi9QYXJlbnQgMiAwIFIKL1Jlc291cmNlcyA8PAovRm9udCA8PAovRjEgNCAwIFIKPj4KPj4KL0NvbnRlbnRzIDUgMCBSCj4+CmVuZG9iago0IDAgb2JqCjw8Ci9UeXBlIC9Gb250Ci9TdWJ0eXBlIC9UeXBlMQovQmFzZUZvbnQgL0hlbHZldGljYQo+PgplbmRvYmoKNSAwIG9iago8PAovTGVuZ3RoIDQ0Cj4+CnN0cmVhbQpCVEQKL0YxIDI0IFRmCjEwMCA3MDAgVGQKPHsqKg==
",
    pillar: "Goshalai Support",
    payment_id: "pay_test_123",
    donor_name: "Test Devotee",
    description: "Test description",
    donor_note: "Test note",
    amount: 1000
  };

  const e = {
    postData: {
      contents: JSON.stringify(testData)
    }
  };

  try {
    const result = doPost(e);
    console.log("Test result:", result.getContent());
  } catch (err) {
    console.error("Test error:", err);
    console.error("Stack:", err.stack);
  }
}
