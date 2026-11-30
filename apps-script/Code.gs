const SHEET_NAME = "Form Responses 1";
// created by the daily workflow when the first applicant joins
const MEMBERS_SHEET_NAME = "Members";
const PENDING = "Pending";
const PASSED = "✅";
const FAILED = "❌";
// the daily workflow replaces Pending with the result of the star check
const STARS_COLUMN = "Have you started OpenWISP repositories";
const TERMS_COLUMN = "Terms and policies";
const CONTACT_COLUMN = "Other contact (Optional)";
// set once the email about the decision is sent
const EMAIL_STATUS_COLUMN = "Email status";
const ID_COLUMN = "ID";
const CLOSED_COLUMN = "Closed on";
const VIDEO_COLUMNS = [
  "Introduction video",
  "Recording of testing your Networking module PR",
];
const LOCK_KEY = "onboarding-lock";
const LOCK_STALE_MS = 60 * 60 * 1000;
// the options of the Terms question, all of them must be checked
const TERMS = [
  "I have read and accept the Contributing Guidelines",
  "I have read and accept the Code of Conduct",
  "I have read and accept the Anti AI Spam Policy",
];
// links of a submission shown as a label; only a single link of the
// expected site becomes clickable, anything else stays as it was typed
const LINKS = [
  {
    column: "Merged PR Link 1",
    label: "Merged PR 1",
    prefix: "https://github.com/",
  },
  {
    column: "Merged PR Link 2",
    label: "Merged PR 2",
    prefix: "https://github.com/",
  },
  {
    column: "Merged PR Link 3 (Networking module)",
    label: "Merged PR 3",
    prefix: "https://github.com/",
  },
  {
    column: "Introduction video",
    label: "Introduction video",
    prefix: "https://drive.google.com/",
  },
  {
    column: "Recording of testing your Networking module PR",
    label: "PR test recording",
    prefix: "https://drive.google.com/",
  },
];

function getHeader(sheet) {
  return sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
}

function getColumn(header, title) {
  const column = header.indexOf(title) + 1;
  if (!column) {
    throw new Error(`The "${title}" column is missing.`);
  }
  return column;
}

// A rich text link is used instead of a HYPERLINK formula, so that
// nothing typed in the Form can end up inside a formula.
function labelLinks(sheet, header, row) {
  for (const link of LINKS) {
    const column = header.indexOf(link.column) + 1;
    if (!column) {
      continue;
    }
    const cell = sheet.getRange(row, column);
    const url = String(cell.getValue()).trim();
    if (!url.startsWith(link.prefix) || /[\s,]/.test(url)) {
      continue;
    }
    cell.setRichTextValue(
      SpreadsheetApp.newRichTextValue()
        .setText(link.label)
        .setLinkUrl(url)
        .build(),
    );
  }
}

// Sheets turns a typed phone number into a number, which drops its "+" and
// aligns it to the right. Keep the contact as it was typed in the Form; the
// leading apostrophe stores it as text, so it can never become a formula.
function keepContactAsText(sheet, header, row, answers) {
  const column = header.indexOf(CONTACT_COLUMN) + 1;
  if (!column) {
    return;
  }
  const cell = sheet.getRange(row, column);
  const typed =
    answers && answers[CONTACT_COLUMN]
      ? answers[CONTACT_COLUMN][0]
      : cell.getDisplayValue();
  if (typed) {
    cell.setValue(`'${typed}`);
  }
}

// Prepares a submission for the daily workflow. answers are the values typed
// in the Form, which are only available when the Form is submitted.
function prepareRow(sheet, header, row, answers) {
  // the Form adds each response as a new row, without the formatting of
  // the rows above
  sheet
    .getRange(row, 1, 1, sheet.getLastColumn())
    .setVerticalAlignment("middle");
  labelLinks(sheet, header, row);
  keepContactAsText(sheet, header, row, answers);
  const terms = sheet.getRange(row, getColumn(header, TERMS_COLUMN));
  const accepted = String(terms.getValue());
  terms.setValue(
    TERMS.every((term) => accepted.includes(term)) ? PASSED : FAILED,
  );
  sheet.getRange(row, getColumn(header, STARS_COLUMN)).setValue(PENDING);
  sheet.getRange(row, getColumn(header, "Validation")).setValue(PENDING);
  sheet
    .getRange(row, getColumn(header, "Decision"))
    .clearContent()
    .clearDataValidations();
  sheet.getRange(row, getColumn(header, EMAIL_STATUS_COLUMN)).clearContent();
  setId(sheet, header, row);
}

function setId(sheet, header, row) {
  const cell = sheet.getRange(row, getColumn(header, ID_COLUMN));
  if (!cell.getValue()) {
    cell.setValue(Utilities.getUuid());
  }
}

function onFormSubmit(e) {
  const sheet = e.range.getSheet();
  if (sheet.getName() !== SHEET_NAME) {
    return;
  }
  prepareRow(sheet, getHeader(sheet), e.range.getRow(), e.namedValues);
}

// Run once by hand from the editor for the rows submitted before the
// script was added. Rows already pending or validated only get an ID.
function processExistingRows() {
  const sheet = SpreadsheetApp.getActive().getSheetByName(SHEET_NAME);
  const header = getHeader(sheet);
  const validation = getColumn(header, "Validation");
  const timestamp = getColumn(header, "Timestamp");
  for (let row = 2; row <= sheet.getLastRow(); row++) {
    if (!sheet.getRange(row, timestamp).getValue()) {
      continue;
    }
    if (sheet.getRange(row, validation).getValue()) {
      setId(sheet, header, row);
    } else {
      prepareRow(sheet, header, row, null);
    }
  }
}

// Settings of the emails, in Project Settings > Script Properties, so another
// organization needs no code change: ORGANIZATION, the GitHub organization of
// the invitation (required to send welcome emails), and REPLY_TO (optional).
function getProperty(name) {
  return PropertiesService.getScriptProperties().getProperty(name) || "";
}

function rejectionEmail(name, validation) {
  const reasons = validation.startsWith(FAILED)
    ? validation.slice(FAILED.length).trim().split("; ")
    : [];
  const lines = [
    `Hi ${name},`,
    "",
    "Thank you for applying to become an OpenWISP contributor. " +
      "Unfortunately, your application could not be accepted" +
      (reasons.length ? ":" : " this time."),
  ];
  if (reasons.length) {
    lines.push("", ...reasons.map((reason) => `- ${reason}`));
    lines.push("", "You can fix these and apply again with the form.");
  } else {
    lines.push("", "You can apply again with the form.");
  }
  lines.push("", "The OpenWISP team");
  return {
    subject: "Your OpenWISP contributor application",
    body: lines.join("\n"),
  };
}

function welcomeEmail(name, username) {
  const org = organization();
  return {
    subject: "Welcome to the OpenWISP community",
    body: [
      `Hi ${name},`,
      "",
      `Your application has been accepted. We've invited your GitHub account ` +
        `${username} to the ${org} organization: please accept the ` +
        "invitation from GitHub's email or at " +
        `https://github.com/orgs/${org}/invitation within 7 days, ` +
        "after which it expires.",
      "",
      "The OpenWISP team",
    ].join("\n"),
  };
}

function organization() {
  const value = getProperty("ORGANIZATION");
  if (!value) {
    throw new Error("Set the ORGANIZATION Script Property");
  }
  return value;
}

function warningEmail(name, username, lastActivity) {
  return {
    subject: "Your OpenWISP membership",
    body: [
      `Hi ${name},`,
      "",
      `We haven't seen any activity from your GitHub account ${username} in ` +
        `OpenWISP repositories since ${lastActivity}. Members who are ` +
        `inactive for 90 days are removed from the ${organization()} ` +
        "organization.",
      "",
      "To stay a member, open or review a pull request, open or comment on " +
        "an issue, or take part in a discussion. If you are removed, you can " +
        "apply again with the form.",
      "",
      "The OpenWISP team",
    ].join("\n"),
  };
}

function removalEmail(name, username, lastActivity) {
  return {
    subject: "Your OpenWISP membership has ended",
    body: [
      `Hi ${name},`,
      "",
      `Your GitHub account ${username} was removed from the ` +
        `${organization()} organization, because it had no activity in ` +
        `OpenWISP repositories since ${lastActivity}.`,
      "",
      "Thank you for your contributions. You are welcome to apply again " +
        "with the form.",
      "",
      "The OpenWISP team",
    ].join("\n"),
  };
}

function revocationEmail(name, username) {
  return {
    subject: "Your OpenWISP membership has ended",
    body: [
      `Hi ${name},`,
      "",
      "A maintainer has revoked the access of your GitHub account " +
        `${username} to the ${organization()} organization, including any ` +
        "pending invitation.",
      "",
      "If you think this is a mistake, please contact the maintainers.",
      "",
      "The OpenWISP team",
    ].join("\n"),
  };
}

// Sends the email of each row whose Email status is Pending, then marks it as
// sent, or as failed with the error. buildEmail returns null for a row
// without an email to send.
function sendQueued(sheet, buildEmail) {
  if (!sheet || sheet.getLastRow() < 2) {
    return;
  }
  const header = getHeader(sheet);
  const status = getColumn(header, EMAIL_STATUS_COLUMN) - 1;
  const rows = sheet
    .getRange(2, 1, sheet.getLastRow() - 1, sheet.getLastColumn())
    .getDisplayValues();
  rows.forEach((values, index) => {
    if (values[status] !== PENDING) {
      return;
    }
    const value = (title) => values[getColumn(header, title) - 1];
    // Stop for today when the quota is used up; the rest stay pending.
    if (MailApp.getRemainingDailyQuota() < 1) {
      return;
    }
    const cell = sheet.getRange(index + 2, status + 1);
    try {
      const email = buildEmail(value);
      if (!email) {
        return;
      }
      const replyTo = getProperty("REPLY_TO");
      MailApp.sendEmail({
        to: value("Email"),
        subject: email.subject,
        body: email.body,
        name: "OpenWISP",
        ...(replyTo ? { replyTo } : {}),
      });
      cell.setValue(PASSED);
    } catch (error) {
      cell.setValue(`${FAILED} ${error.message}`);
    }
  });
}

// Run by a time-driven trigger. Sends the emails queued by the daily
// workflow (decisions and revocations) and by the weekly review (inactivity).
function sendPendingEmails() {
  withScriptLock(sendEmails);
}

function withScriptLock(task) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5 * 60 * 1000)) {
    console.log("Another task of the script is running: try again later");
    return;
  }
  try {
    task();
  } finally {
    lock.releaseLock();
  }
}

function sendEmails() {
  const spreadsheet = SpreadsheetApp.getActive();
  sendQueued(spreadsheet.getSheetByName(SHEET_NAME), (value) => {
    if (value("Invite status") === "Revoked") {
      return revocationEmail(value("Full Name"), value("Github Username"));
    }
    const decision = value("Decision").toLowerCase();
    if (decision === "accept") {
      return welcomeEmail(value("Full Name"), value("Github Username"));
    }
    if (decision === "reject") {
      return rejectionEmail(value("Full Name"), value("Validation"));
    }
    return null;
  });
  sendQueued(spreadsheet.getSheetByName(MEMBERS_SHEET_NAME), (value) => {
    const lastActivity = value("Last activity") || value("Joined on");
    if (value("Removed on")) {
      return removalEmail(value("Full Name"), value("Username"), lastActivity);
    }
    if (value("Warned on")) {
      return warningEmail(value("Full Name"), value("Username"), lastActivity);
    }
    return null;
  });
}

function workflowRunning(spreadsheet) {
  return spreadsheet.getDeveloperMetadata().some((item) => {
    if (item.getKey() !== LOCK_KEY) {
      return false;
    }
    const [owner, since] = item.getValue().split(" ");
    return (
      owner === "workflow" &&
      Date.now() - new Date(since).getTime() < LOCK_STALE_MS
    );
  });
}

function removeLock(spreadsheet) {
  spreadsheet
    .getDeveloperMetadata()
    .filter((item) => item.getKey() === LOCK_KEY)
    .forEach((item) => item.remove());
}

function cleanUp() {
  withScriptLock(() => {
    const spreadsheet = SpreadsheetApp.getActive();
    if (workflowRunning(spreadsheet)) {
      console.log("The daily workflow is running: cleanup skipped");
      return;
    }
    removeLock(spreadsheet);
    spreadsheet.addDeveloperMetadata(
      LOCK_KEY,
      `cleanup ${new Date().toISOString()}`,
      SpreadsheetApp.DeveloperMetadataVisibility.DOCUMENT,
    );
    try {
      console.log(
        JSON.stringify(cleanRows(spreadsheet.getSheetByName(SHEET_NAME))),
      );
    } finally {
      removeLock(spreadsheet);
    }
  });
}

function driveIds(text) {
  return [...String(text).matchAll(/(?:[?&]id=|\/d\/)([\w-]{10,})/g)].map(
    (match) => match[1],
  );
}

function findResponse(responses, timestamp, email) {
  const time = new Date(timestamp).getTime();
  return responses.find(
    (response) =>
      Math.abs(response.getTimestamp().getTime() - time) < 2000 &&
      response
        .getItemResponses()
        .some(
          (answer) =>
            answer.getItem().getTitle() === "Email" &&
            String(answer.getResponse()).trim().toLowerCase() ===
              email.trim().toLowerCase(),
        ),
  );
}

function cleanRows(sheet) {
  const counts = { rows: 0, uploads: 0, responses: 0, deleted: 0, failed: 0 };
  if (!sheet || sheet.getLastRow() < 2) {
    return counts;
  }
  const days = Number(getProperty("CLEANUP_DAYS") || 30);
  const dryRun = getProperty("CLEANUP_DRY_RUN") === "true";
  const cutoff = new Date(Date.now() - days * 24 * 60 * 60 * 1000)
    .toISOString()
    .slice(0, 10);
  const header = getHeader(sheet);
  const column = (title) => getColumn(header, title) - 1;
  const range = sheet.getRange(
    2,
    1,
    sheet.getLastRow() - 1,
    sheet.getLastColumn(),
  );
  const values = range.getDisplayValues();
  const raw = range.getValues();
  const links = range.getRichTextValues();
  const form = sheet.getFormUrl() ? FormApp.openByUrl(sheet.getFormUrl()) : null;
  const responses = form ? form.getResponses() : [];
  const uploads = VIDEO_COLUMNS.map((title) => header.indexOf(title)).filter(
    (index) => index >= 0,
  );
  for (let index = values.length - 1; index >= 0; index--) {
    const closed = values[index][column(CLOSED_COLUMN)];
    if (!closed || closed > cutoff) {
      continue;
    }
    const joined = values[index][column("Invite status")] === "Joined";
    const files = uploads.flatMap((upload) =>
      driveIds(links[index][upload].getLinkUrl() || values[index][upload]),
    );
    const response = findResponse(
      responses,
      raw[index][column("Timestamp")],
      values[index][column("Email")],
    );
    if (joined && !files.length && !response) {
      continue;
    }
    counts.rows++;
    if (dryRun) {
      continue;
    }
    for (const id of files) {
      try {
        DriveApp.getFileById(id).setTrashed(true);
        counts.uploads++;
      } catch (error) {
        counts.failed++;
      }
    }
    if (response) {
      form.deleteResponse(response.getId());
      counts.responses++;
    }
    if (joined) {
      for (const upload of uploads) {
        sheet.getRange(index + 2, upload + 1).clearContent();
      }
    } else {
      sheet.deleteRow(index + 2);
      counts.deleted++;
    }
  }
  return counts;
}
