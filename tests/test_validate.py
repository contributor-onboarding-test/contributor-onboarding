import unittest
from datetime import date, datetime
from unittest import mock

from gspread.exceptions import WorksheetNotFound

from onboarding import settings
from onboarding.github import InviteError, RemovalError, TemporaryError
from onboarding.sheet import Sheet, SheetError
from onboarding.validate import run

from .test_checks import FakeGitHub

HEADER = [
    "Timestamp",
    "Full Name",
    "Email",
    "Github Username",
    "Merged PR Link 1",
    "Merged PR Link 2",
    "Merged PR Link 3 (Networking module)",
    "Have you started OpenWISP repositories",
    "Weekly meeting 1",
    "Weekly meeting 2",
]
RESULTS = ["Validation", "Decision", "Email status", "Invite status", "ID", "Closed on"]
FULL = HEADER + RESULTS


def row(name="Deepanshu Sahu", username="dee077"):
    return [
        "11/19/2026 9:44:24",
        name,
        "d@example.com",
        username,
        "https://github.com/openwisp/openwisp-users/pull/1",
        "https://github.com/openwisp/openwisp-utils/pull/2",
        "https://github.com/openwisp/openwisp-controller/pull/3",
        "Pending",
        "11/4/2026",
        "11/18/2026",
    ]


def unformatted(value):
    """Returns the value as the Sheets API does without formatting."""
    try:
        day = datetime.strptime(value, "%m/%d/%Y").date()
    except ValueError:
        return value
    return (day - date(1899, 12, 30)).days


class FakeSpreadsheet:
    def __init__(self, links):
        self.links = links
        self.requests = []
        self.params = None
        self.worksheets = {}

    def worksheet(self, title):
        if title not in self.worksheets:
            raise WorksheetNotFound(title)
        return self.worksheets[title]

    def add_worksheet(self, title, rows, cols):
        self.worksheets[title] = FakeWorksheet([], col_count=cols)
        return self.worksheets[title]

    def batch_update(self, body):
        self.requests.extend(body["requests"])

    def fetch_sheet_metadata(self, params):
        self.params = params
        rows = []
        for (row, column), url in self.links.items():
            while len(rows) < row:
                rows.append({"values": []})
            values = rows[row - 1]["values"]
            while len(values) <= column:
                values.append({})
            values[column] = {"hyperlink": url}
        return {"sheets": [{"data": [{"rowData": rows}]}]}


class FakeWorksheet:
    id = 7
    title = "Form Responses 1"

    def __init__(self, rows, col_count=None, links=None, ids=True):
        """ids gives each row an ID, as the Apps Script does when it is submitted."""
        self.rows = rows
        if ids and rows and "ID" in rows[0]:
            index = rows[0].index("ID")
            for number, values in enumerate(rows[1:], start=2):
                if any(values):
                    values.extend([""] * (index + 1 - len(values)))
                    values[index] = values[index] or f"id-{number}"
        self.col_count = col_count or max([len(values) for values in rows] + [10])
        self.updates = []
        self.spreadsheet = FakeSpreadsheet(links or {})

    def col_values(self, column):
        return [
            values[column - 1] if column <= len(values) else "" for values in self.rows
        ]

    def get_all_values(self, value_render_option=None):
        if value_render_option is None:
            return [list(values) for values in self.rows]
        return [[unformatted(value) for value in row] for row in self.rows]

    def add_cols(self, count):
        self.col_count += count

    def batch_update(self, values):
        self.updates.extend(values)

    @property
    def row_count(self):
        return max(len(self.rows), 100)

    def add_rows(self, count):
        self.rows = self.rows + [[] for _ in range(count)]

    def update(self, values, range_name, value_input_option):
        start = int(range_name[1:])
        while len(self.rows) < start + len(values) - 1:
            self.rows.append([])
        for offset, values_row in enumerate(values):
            self.rows[start - 1 + offset] = list(values_row)


def written(worksheet):
    return {update["range"]: update["values"][0][0] for update in worksheet.updates}


class TestValidate(unittest.TestCase):
    def test_results_are_written(self):
        worksheet = FakeWorksheet(
            [FULL, row(), row(name="Someone Else"), ["", "", "", ""]]
        )
        counts = run(Sheet(worksheet), FakeGitHub())
        self.assertEqual(
            counts,
            {
                "pending": 2,
                "passed": 1,
                "failed": 1,
                "failed account": 1,
                "emails queued": 1,
            },
        )
        self.assertEqual(
            written(worksheet),
            {
                "K2": "✅",
                "L2": "Pending",
                "H2": "✅",
                "K3": "❌ the Name on your GitHub profile does not match"
                " your Full Name",
                "L3": "Reject",
                "M3": "Pending",
                "H3": "✅",
            },
        )
        passed, rejected = worksheet.spreadsheet.requests
        self.assertEqual(rejected["setDataValidation"]["range"]["startRowIndex"], 2)
        rule = passed["setDataValidation"]
        self.assertEqual(
            rule["range"],
            {
                "sheetId": 7,
                "startRowIndex": 1,
                "endRowIndex": 2,
                "startColumnIndex": 11,
                "endColumnIndex": 12,
            },
        )
        self.assertEqual(
            [
                value["userEnteredValue"]
                for value in rule["rule"]["condition"]["values"]
            ],
            ["Pending", "Accept", "Reject"],
        )

    def test_result_columns_are_added(self):
        worksheet = FakeWorksheet([HEADER + RESULTS[:4], row() + ["", "", "", ""]])
        counts = run(Sheet(worksheet), FakeGitHub())
        self.assertEqual(counts, {})
        self.assertEqual(worksheet.col_count, 16)
        self.assertEqual(written(worksheet), {"O1": "ID", "P1": "Closed on"})
        headers = worksheet.spreadsheet.requests
        self.assertEqual(
            [header["repeatCell"]["range"]["startColumnIndex"] for header in headers],
            [14, 15],
        )
        self.assertEqual(
            headers[0]["repeatCell"]["cell"]["userEnteredFormat"],
            {"textFormat": {"bold": True}, "verticalAlignment": "MIDDLE"},
        )

        with self.subTest("a dry run adds no column"):
            worksheet = FakeWorksheet([HEADER, row()])
            run(Sheet(worksheet), FakeGitHub(), dry_run=True)
            self.assertEqual(worksheet.col_count, 10)
            self.assertEqual(worksheet.updates, [])

    def test_rows_are_written_where_they_are_now(self):
        worksheet = FakeWorksheet([FULL, row(), row(name="Someone Else")])
        sheet = Sheet(worksheet)
        del worksheet.rows[1]
        counts = run(sheet, FakeGitHub())
        self.assertEqual(counts["pending"], 2)
        self.assertEqual(sheet.lost, 3)
        self.assertEqual(
            written(worksheet)["K2"],
            "❌ the Name on your GitHub profile does not match your Full Name",
        )
        self.assertNotIn("K3", written(worksheet))

    def test_pending_rows_are_validated(self):
        header = FULL
        worksheet = FakeWorksheet(
            [
                header,
                row() + ["pending", "", ""],
                row() + ["✅", "Accept", "✅"],
                row(name="Someone Else") + ["❌ x", "Reject", "✅"],
            ],
        )
        counts = run(Sheet(worksheet), FakeGitHub(), today=date(2026, 11, 30))
        self.assertEqual(counts, {"pending": 1, "passed": 1, "closed": 1})
        self.assertEqual(
            written(worksheet),
            {"K2": "✅", "L2": "Pending", "H2": "✅", "P4": "2026-11-30"},
        )

    def test_star_column(self):
        with self.subTest("failed star check"):
            worksheet = FakeWorksheet([FULL, row()])
            run(Sheet(worksheet), FakeGitHub(stars={}))
            self.assertEqual(written(worksheet)["H2"], "❌")

        with self.subTest(
            "the star check does not run for a member"
        ), mock.patch.object(settings, "SKIP_MEMBERSHIP_CHECK", False):
            worksheet = FakeWorksheet([FULL, row()])
            run(Sheet(worksheet), FakeGitHub(members={"dee077"}))
            self.assertNotIn("H2", written(worksheet))

    def test_links_behind_labels_are_validated(self):
        labelled = row()
        links = {}
        for index, label in (
            (4, "Merged PR 1"),
            (5, "Merged PR 2"),
            (6, "Merged PR 3"),
        ):
            links[(2, index)] = labelled[index]
            labelled[index] = label
        worksheet = FakeWorksheet([FULL, labelled], links=links)
        counts = run(Sheet(worksheet), FakeGitHub())
        self.assertEqual(counts, {"pending": 1, "passed": 1})
        self.assertEqual(
            worksheet.spreadsheet.params,
            {
                "ranges": "'Form Responses 1'",
                "fields": "sheets.data.rowData.values.hyperlink",
            },
        )

    def test_temporary_errors_are_retried(self):
        class BrokenGitHub(FakeGitHub):
            def user(self, username):
                raise TemporaryError("rate limited")

        worksheet = FakeWorksheet([FULL, row()])
        counts = run(Sheet(worksheet), BrokenGitHub())
        self.assertEqual(counts, {"pending": 1, "retry": 1})
        self.assertEqual(written(worksheet), {})
        self.assertEqual(worksheet.spreadsheet.requests, [])

    def decided(self, *rows):
        header = FULL
        return FakeWorksheet([header] + [row() + values for values in rows])

    def test_decisions(self):
        worksheet = self.decided(
            ["✅", "Accept", ""],
            ["✅", "reject", ""],
            ["❌ x", "Accept", ""],
            ["✅", "Pending", ""],
            ["✅", "Accept", "✅"],
        )
        github = FakeGitHub()
        counts = run(Sheet(worksheet), github)
        self.assertEqual(
            counts,
            {"invited": 1, "emails queued": 2, "accepted without passing": 1},
        )
        self.assertEqual(
            github.invited, [(settings.MEMBERSHIP_ORG, "community", "dee077")]
        )
        self.assertEqual(
            written(worksheet), {"M2": "Pending", "N2": "Invited", "M3": "Pending"}
        )

    def test_invite_errors(self):
        with self.subTest("a refused invite is reported in the row"):
            worksheet = self.decided(["✅", "Accept", ""])
            error = InviteError("GitHub refused the invite (HTTP 422)")
            counts = run(Sheet(worksheet), FakeGitHub(invite_error=error))
            self.assertEqual(counts, {"invites failed": 1})
            self.assertEqual(
                written(worksheet), {"M2": "❌ GitHub refused the invite (HTTP 422)"}
            )

        with self.subTest("a temporary error is retried on the next run"):
            worksheet = self.decided(["✅", "Accept", ""])
            github = FakeGitHub(invite_error=TemporaryError("rate limited"))
            self.assertEqual(run(Sheet(worksheet), github), {"retry": 1})
            self.assertEqual(written(worksheet), {})

    def test_invites_are_followed(self):
        worksheet = FakeWorksheet(
            [
                FULL,
                row() + ["✅", "Accept", "✅", "Invited"],
                row(username="gone") + ["✅", "Accept", "✅", "Invited"],
                row(username="waiting") + ["✅", "Accept", "✅", "Invited"],
            ],
        )
        github = FakeGitHub(members={"dee077"}, pending_invites={"waiting"})
        counts = run(Sheet(worksheet), github, today=date(2026, 11, 26))
        self.assertEqual(counts, {"joined": 1, "invites expired": 1})
        self.assertEqual(written(worksheet), {"N2": "Joined", "N3": "Expired"})
        members = worksheet.spreadsheet.worksheets["Members"]
        self.assertEqual(
            members.rows,
            [
                list(settings.MEMBER_COLUMNS.values()),
                ["1", "dee077", "Deepanshu Sahu", "d@example.com", "2026-11-26"]
                + [""] * 5,
            ],
        )
        dropdown, header = worksheet.spreadsheet.requests
        self.assertEqual(
            [
                value["userEnteredValue"]
                for value in dropdown["setDataValidation"]["rule"]["condition"][
                    "values"
                ]
            ],
            list(settings.MEMBER_DECISIONS),
        )
        self.assertEqual(
            header["repeatCell"]["range"]["endColumnIndex"],
            len(settings.MEMBER_COLUMNS),
        )

        with self.subTest("a member is added once"):
            worksheet.rows[1][-1] = "Invited"
            run(Sheet(worksheet), github, today=date(2026, 11, 27))
            self.assertEqual(len(members.rows), 2)

        with self.subTest("a member is written below the last member"):
            empty = [""] * len(settings.MEMBER_COLUMNS)
            members.rows = [
                list(settings.MEMBER_COLUMNS.values()),
                ["2", "other"] + empty[2:],
                *([empty] * 98),
            ]
            worksheet.rows[1][-1] = "Invited"
            run(Sheet(worksheet), github, today=date(2026, 11, 27))
            self.assertEqual(members.rows[2][:2], ["1", "dee077"])
            self.assertEqual(members.rows[3], empty)

        with self.subTest("a dry run does not create the Members tab"):
            worksheet.rows[1][-1] = "Invited"
            del worksheet.spreadsheet.worksheets["Members"]
            counts = run(Sheet(worksheet), github, dry_run=True)
            self.assertEqual(counts["joined"], 1)
            self.assertEqual(worksheet.spreadsheet.worksheets, {})

    def revoke(self, invite_status, decision="Revoke", **github):
        worksheet = self.decided(["✅", decision, "✅", invite_status])
        member = ["1", "dee077", "Deepanshu Sahu", "d@example.com", "2026-10-01"]
        self.members = FakeWorksheet([list(settings.MEMBER_COLUMNS.values()), member])
        worksheet.spreadsheet.worksheets["Members"] = self.members
        dry_run = github.pop("dry_run", False)
        self.github = FakeGitHub(**github)
        counts = run(
            Sheet(worksheet), self.github, dry_run=dry_run, today=date(2026, 11, 30)
        )
        return counts, written(worksheet)

    def test_revocations(self):
        with self.subTest("a member is removed"):
            counts, cells = self.revoke("Joined", members={"dee077"})
            self.assertEqual(counts, {"revoked": 1, "emails queued": 1})
            self.assertEqual(cells, {"M2": "Pending", "N2": "Revoked"})
            self.assertEqual(self.github.removed, [(settings.MEMBERSHIP_ORG, "dee077")])
            self.assertEqual(
                written(self.members), {"H2": "2026-11-30", "I2": "access revoked"}
            )

        with self.subTest("a pending invitation is cancelled"):
            counts, cells = self.revoke("Invited", pending_invites={"dee077"})
            self.assertEqual(counts, {"revoked": 1, "emails queued": 1})
            self.assertEqual(cells, {"M2": "Pending", "N2": "Revoked"})
            self.assertEqual(self.github.removed, [(settings.MEMBERSHIP_ORG, "dee077")])
            self.assertEqual(written(self.members), {})

        with self.subTest("no email when the member already left"):
            counts, cells = self.revoke("Joined")
            self.assertEqual(counts, {"revoked": 1})
            self.assertEqual(cells, {"N2": "Revoked"})
            self.assertEqual(self.github.removed, [])

        with self.subTest("an owner is left to a maintainer"):
            counts, cells = self.revoke("Joined", members={"dee077"}, owners={"dee077"})
            self.assertEqual(counts, {"revocations failed": 1})
            self.assertEqual(
                cells, {"M2": "❌ cannot revoke: is an owner of the organization"}
            )
            self.assertEqual(self.github.removed, [])

        with self.subTest("GitHub refuses the removal"):
            counts, cells = self.revoke(
                "Joined",
                members={"dee077"},
                removal_error=RemovalError("GitHub refused the removal (HTTP 403)"),
            )
            self.assertEqual(counts, {"revocations failed": 1})
            self.assertEqual(cells, {"M2": "❌ GitHub refused the removal (HTTP 403)"})

        with self.subTest("a dry run removes no one"):
            counts, cells = self.revoke("Joined", members={"dee077"}, dry_run=True)
            self.assertEqual(counts, {"to revoke": 1})
            self.assertEqual(self.github.removed, [])
            self.assertEqual(cells, {})

    def test_revoked_applicant_accepted_again(self):
        counts, cells = self.revoke("Revoked", decision="Accept")
        self.assertEqual(counts, {"invited": 1, "emails queued": 1})
        self.assertEqual(cells, {"M2": "Pending", "N2": "Invited"})
        self.assertEqual(
            self.github.invited, [(settings.MEMBERSHIP_ORG, settings.TEAM, "dee077")]
        )

        with self.subTest("the review restarts when they join again"):
            removed = ["", "", "2026-11-30", "access revoked", "✅"]
            worksheet = self.decided(["✅", "Accept", "✅", "Invited"])
            member = ["1", "dee077", "Deepanshu Sahu", "d@example.com", "2026-10-01"]
            members = FakeWorksheet(
                [list(settings.MEMBER_COLUMNS.values()), member + removed]
            )
            worksheet.spreadsheet.worksheets["Members"] = members
            run(
                Sheet(worksheet),
                FakeGitHub(members={"dee077"}),
                today=date(2026, 12, 7),
            )
            self.assertEqual(
                written(members),
                {
                    "E2": "2026-12-07",
                    "F2": "",
                    "G2": "",
                    "H2": "",
                    "I2": "",
                    "J2": "",
                },
            )

    def test_finished_rows_are_closed(self):
        worksheet = self.decided(
            ["✅", "Accept", "✅", "Joined"],
            ["✅", "Accept", "✅", "Expired"],
            ["✅", "Revoke", "✅", "Revoked"],
            ["❌ x", "Reject", "✅", ""],
            ["❌ x", "Reject", "Pending", ""],
            ["✅", "Revoke", "✅", "Joined"],
            ["✅", "Accept", "Pending", "Invited"],
            ["✅", "Accept", "✅", "Joined", "", "2026-11-01"],
        )
        github = FakeGitHub(members={"dee077"}, removal_error=RemovalError("no"))
        counts = run(Sheet(worksheet), github, today=date(2026, 11, 30))
        self.assertEqual(counts["closed"], 4)
        closed = {
            cell: value for cell, value in written(worksheet).items() if cell[0] == "P"
        }
        self.assertEqual(closed, dict.fromkeys(["P2", "P3", "P4", "P5"], "2026-11-30"))

        with self.subTest("accepting a revoked row again reopens it"):
            worksheet = self.decided(
                ["✅", "Accept", "✅", "Revoked", "", "2026-11-01"]
            )
            run(Sheet(worksheet), FakeGitHub(), today=date(2026, 11, 30))
            self.assertEqual(written(worksheet)["P2"], "")
            self.assertEqual(written(worksheet)["N2"], "Invited")

    def test_dry_run_does_not_invite(self):
        worksheet = self.decided(["✅", "Accept", ""])
        github = FakeGitHub()
        self.assertEqual(run(Sheet(worksheet), github, dry_run=True), {"to invite": 1})
        self.assertEqual(github.invited, [])
        self.assertEqual(worksheet.updates, [])

    def test_dry_run_writes_nothing(self):
        worksheet = FakeWorksheet([FULL, row()])
        counts = run(Sheet(worksheet), FakeGitHub(), dry_run=True)
        self.assertEqual(counts, {"pending": 1, "passed": 1})
        self.assertEqual(worksheet.updates, [])

    def test_meeting_dates_are_read_as_dates(self):
        worksheet = FakeWorksheet([FULL, row()[:8] + ["11/5/2026", "not a date"]])
        counts = run(Sheet(worksheet), FakeGitHub())
        self.assertEqual(counts["failed meetings"], 1)
        self.assertEqual(
            written(worksheet)["K2"],
            "❌ weekly meeting 1 on 05 November 2026 is a Thursday, but the "
            "meetings are on Wednesdays; weekly meeting 2 is not a date",
        )

    def test_columns(self):
        with self.subTest("a missing Form column"):
            with self.assertRaisesRegex(SheetError, '"Email" is missing'):
                Sheet(FakeWorksheet([[c for c in HEADER if c != "Email"]]))

        with self.subTest("a duplicated column"):
            with self.assertRaisesRegex(SheetError, "appears more than once"):
                Sheet(FakeWorksheet([HEADER + ["Email"]]))
