from gspread.exceptions import WorksheetNotFound
from gspread.utils import rowcol_to_a1

from . import settings
from .sheet import SheetError, header_format


def removal_blocker(github, login, membership):
    """Returns why the member must not be removed automatically, or None."""
    if membership["role"] == "admin":
        return "is an owner of the organization"
    teams = github.teams(settings.MEMBERSHIP_ORG, login)
    if set(teams) - {settings.TEAM}:
        return "is in other teams"
    return None


def open_members(spreadsheet, create):
    """Returns the Members tab, or None when it does not exist and create is False."""
    try:
        return spreadsheet.worksheet(settings.MEMBERS_WORKSHEET)
    except WorksheetNotFound:
        if not create:
            return None
    worksheet = spreadsheet.add_worksheet(
        settings.MEMBERS_WORKSHEET, rows=100, cols=len(settings.MEMBER_COLUMNS)
    )
    column = list(settings.MEMBER_COLUMNS).index("exempt")
    spreadsheet.batch_update(
        {
            "requests": [
                header_format(worksheet.id, 0, len(settings.MEMBER_COLUMNS)),
                {
                    "setDataValidation": {
                        "range": {
                            "sheetId": worksheet.id,
                            "startRowIndex": 1,
                            "startColumnIndex": column,
                            "endColumnIndex": column + 1,
                        },
                        "rule": {"condition": {"type": "BOOLEAN"}},
                    }
                },
            ]
        }
    )
    return worksheet


class Members:
    """Reads the Members tab and buffers its writes, sent at once by save()."""

    def __init__(self, worksheet):
        self.worksheet = worksheet
        self.rows = worksheet.get_all_values() if worksheet else []
        self.header = (
            self.rows[0] if self.rows else list(settings.MEMBER_COLUMNS.values())
        )
        self.columns = {}
        for key, title in settings.MEMBER_COLUMNS.items():
            if title not in self.header:
                raise SheetError(
                    f'the column "{title}" is missing from {settings.MEMBERS_WORKSHEET}'
                )
            self.columns[key] = self.header.index(title)
        self.new_rows = []
        self.values = []

    def _cell(self, row, key):
        values = self.rows[row - 1]
        index = self.columns[key]
        return values[index].strip() if index < len(values) else ""

    def ids(self):
        ids = {self._cell(row, "github_id") for row in range(2, len(self.rows) + 1)}
        index = self.columns["github_id"]
        return ids | {values[index] for values in self.new_rows}

    def row_of(self, github_id):
        """Returns the row of the member, or None."""
        for row in range(2, len(self.rows) + 1):
            if self._cell(row, "github_id") == github_id:
                return row
        return None

    def revoke(self, github_id, today):
        row = self.row_of(github_id)
        if row is None:
            return
        self.set(row, "removed", today.isoformat())
        self.set(row, "note", "access revoked")
        if self._cell(row, "email_status") == settings.PENDING:
            self.set(row, "email_status", "")

    def rejoin(self, github_id, today):
        """Restarts the review of a member who was removed and joined again."""
        row = self.row_of(github_id)
        if row is None or not self._cell(row, "removed"):
            return
        self.set(row, "joined", today.isoformat())
        for key in ("last_activity", "warned", "removed", "note", "email_status"):
            self.set(row, key, "")

    def add(self, member):
        values = [""] * len(self.header)
        for key, value in member.items():
            values[self.columns[key]] = value
        self.new_rows.append(values)

    def active(self):
        """Yields the members who were not removed and have not left."""
        for row in range(2, len(self.rows) + 1):
            if self._cell(row, "github_id") and not self._cell(row, "removed"):
                yield row, {key: self._cell(row, key) for key in self.columns}

    def _next_row(self):
        exempt = self.columns["exempt"]
        used = [
            number
            for number, values in enumerate(self.rows, 1)
            if any(
                value.strip() for index, value in enumerate(values) if index != exempt
            )
        ]
        return max(used, default=1) + 1

    def set(self, row, key, value):
        self.values.append(
            {"range": rowcol_to_a1(row, self.columns[key] + 1), "values": [[value]]}
        )

    def save(self, spreadsheet=None):
        """spreadsheet is where the tab is created when it does not exist."""
        if self.worksheet is None:
            if not self.new_rows:
                return
            self.worksheet = open_members(spreadsheet, create=True)
        if self.new_rows:
            rows = self.new_rows if self.rows else [self.header] + self.new_rows
            start = self._next_row() if self.rows else 1
            end = start + len(rows) - 1
            if end > self.worksheet.row_count:
                self.worksheet.add_rows(end - self.worksheet.row_count)
            # Kept as typed: Sheets would turn the dates into numbers.
            self.worksheet.update(rows, f"A{start}", value_input_option="RAW")
        if self.values:
            self.worksheet.batch_update(self.values)
