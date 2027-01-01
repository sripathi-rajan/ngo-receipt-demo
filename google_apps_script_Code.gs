const SHEET_ID = "PASTE_YOUR_SPREADSHEET_ID_HERE";
const ROOT_DRIVE_FOLDER = "NGO Receipts";

function getOrCreateLabel(name) {
  return GmailApp.getUserLabelByName(name) || GmailApp.createLabel(name);
}

function getOrCreateSubfolder(rootName, subName) {
  const roots = DriveApp.getFoldersByName(rootName);
  const root = roots.hasNext() ? roots.next() : DriveApp.createFolder(rootName);
  const subs = root.getFoldersByName(subName);
  return subs.hasNext() ? subs.next() : root.createFolder(subName);
}

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  if (data.secret !== "my_mail_secret_123") {
    return ContentService.createTextOutput("unauthorized");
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

  if (SHEET_ID && SHEET_ID !== "PASTE_YOUR_SPREADSHEET_ID_HERE") {
    const sheet = SpreadsheetApp.openById(SHEET_ID).getSheetByName("Donations");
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
  }

  return ContentService.createTextOutput("ok");
}
