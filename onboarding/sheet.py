from datetime import date, timedelta

from gspread.utils import ValueRenderOption, absolute_range_name, rowcol_to_a1

from . import settings

# Sheets stores a date as the number of days since this one.
SHEETS_EPOCH = date(1899, 12, 30)


class SheetError(Exception):
    pass


def header_format(sheet_id, column, width=1):
    """Returns a request that makes header cells bold and vertically centered."""
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 0,
                "endRowIndex": 1,
                "startColumnIndex": column,
                "endColumnIndex": column + width,
            },
            "cell": {
                "userEnteredFormat": {
                    "textFormat": {"bold": True},
                    "verticalAlignment": "MIDDLE",
                }
            },
            "fields": "userEnteredFormat.textFormat.bold,"
            "userEnteredFormat.verticalAlignment",
        }
    }


class Sheet:
    """Reads applications and buffers result writes, sent at once by save()."""

    def __init__(self, worksheet):
        self.worksheet = worksheet
        self.rows = worksheet.get_all_values()
        self.raw_rows = worksheet.get_all_values(
            value_render_option=ValueRenderOption.unformatted
        )
        self.header = self.rows[0] if self.rows else []
        self.links = self._links()
        self.columns = {}
        for key, title in settings.FORM_COLUMNS.items():
            self.columns[key] = self._find(title, required=True)
        self.new_headers = []
        for key, title in settings.RESULT_COLUMNS.items():
            index = self._find(title)
            if index is None:
                index = len(self.header) + len(self.new_headers)
                self.new_headers.append((index, title))
            self.columns[key] = index
        self.values = []
        self.dropdowns = []
        self.lost = 0
        self.changed = set()

    def _find(self, title, required=False):
        matches = [index for index, value in enumerate(self.header) if value == title]
        if len(matches) > 1:
            raise SheetError(f'the column "{title}" appears more than once')
        if not matches:
            if required:
                raise SheetError(f'the column "{title}" is missing')
            return None
        return matches[0]

    def _links(self):
        """Returns the URL behind each cell labelled by the Apps Script of the Sheet."""
        metadata = self.worksheet.spreadsheet.fetch_sheet_metadata(
            {
                "ranges": absolute_range_name(self.worksheet.title),
                "fields": "sheets.data.rowData.values.hyperlink",
            }
        )
        data = metadata["sheets"][0].get("data") or [{}]
        return {
            (row, column): cell["hyperlink"]
            for row, values in enumerate(data[0].get("rowData", []), start=1)
            for column, cell in enumerate(values.get("values", []))
            if cell.get("hyperlink")
        }

    def _cell(self, row, key):
        values = self.rows[row - 1]
        index = self.columns[key]
        if (row, index) in self.links:
            return self.links[(row, index)].strip()
        return values[index].strip() if index < len(values) else ""

    def _ready(self):
        """Yields the rows with an ID, set by the Apps Script, so writes find them."""
        for row in range(2, len(self.rows) + 1):
            if self._cell(row, "id"):
                yield row

    def pending(self):
        for row in self._ready():
            # Maintainers can type Pending by hand to have a row checked again.
            validation = self._cell(row, "validation").casefold()
            if self._cell(row, "username") and validation in (
                "",
                settings.PENDING.casefold(),
            ):
                application = {
                    key: self._cell(row, key) for key in settings.FORM_COLUMNS
                }
                for key in settings.DATE_COLUMNS:
                    application[key] = self._date(row, key)
                yield row, application

    def _date(self, row, key):
        """Returns None when the cell does not hold a date."""
        values = self.raw_rows[row - 1]
        index = self.columns[key]
        value = values[index] if index < len(values) else ""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return SHEETS_EPOCH + timedelta(days=int(value))

    def decided(self):
        """Yields (row, accepted, passed, username) for decided rows not emailed yet."""
        _pending, accept, reject = settings.DECISIONS
        for row in self._ready():
            username = self._cell(row, "username")
            decision = self._cell(row, "decision").casefold()
            if (
                username
                and not self._cell(row, "email_status")
                and decision in (accept.casefold(), reject.casefold())
            ):
                passed = self._cell(row, "validation") == settings.PASSED
                yield row, decision == accept.casefold(), passed, username

    def revocations(self):
        """Yields (row, username) for invited or joined rows set to Revoke."""
        revoke = settings.MEMBER_DECISIONS[1].casefold()
        for row in self._ready():
            if self._cell(row, "decision").casefold() == revoke and self._cell(
                row, "invite_status"
            ) in (settings.INVITED, settings.JOINED):
                yield row, self._cell(row, "username")

    def reaccepted(self):
        """Yields (row, username) for revoked rows set back to Accept."""
        accept = settings.MEMBER_DECISIONS[0].casefold()
        for row in self._ready():
            if (
                self._cell(row, "decision").casefold() == accept
                and self._cell(row, "invite_status") == settings.REVOKED
            ):
                yield row, self._cell(row, "username")

    def closable(self):
        """Yields the rows that are finished: the Apps Script cleans them up later."""
        reject = settings.DECISIONS[2].casefold()
        revoke = settings.MEMBER_DECISIONS[1].casefold()
        for row in self._ready():
            if self._cell(row, "closed") or row in self.changed:
                continue
            invite_status = self._cell(row, "invite_status")
            email_status = self._cell(row, "email_status")
            if (
                self._cell(row, "decision").casefold() == revoke
                and invite_status != settings.REVOKED
            ):
                continue
            if (
                invite_status in (settings.JOINED, settings.EXPIRED)
                or (
                    invite_status == settings.REVOKED
                    and email_status != settings.PENDING
                )
                or (
                    self._cell(row, "decision").casefold() == reject
                    and email_status == settings.PASSED
                )
            ):
                yield row

    def invited(self):
        """Yields the rows invited to the organization who have not joined yet."""
        for row in self._ready():
            if self._cell(row, "invite_status") == settings.INVITED:
                yield row, {
                    key: self._cell(row, key) for key in ("username", "name", "email")
                }

    def set_result(self, row, errors, star_errors=None):
        """star_errors is None when the star check did not run."""
        pending, _accept, reject = settings.DECISIONS
        result = {
            "validation": (
                f"{settings.FAILED} {'; '.join(errors)}" if errors else settings.PASSED
            ),
            "decision": reject if errors else pending,
        }
        if errors:
            # queues the email of the rejection
            result["email_status"] = settings.PENDING
        if star_errors is not None:
            result["stars"] = settings.FAILED if star_errors else settings.PASSED
        for key, value in result.items():
            self._write(row, key, value)
        # A maintainer can still change the decision, including a rejection.
        self.dropdowns.append((self._cell(row, "id"), settings.DECISIONS))

    def set_member_dropdown(self, row):
        self.dropdowns.append((self._cell(row, "id"), settings.MEMBER_DECISIONS))

    def set_email_status(self, row, value):
        self._write(row, "email_status", value)

    def set_invite_status(self, row, value):
        self._write(row, "invite_status", value)
        self.changed.add(row)

    def set_closed(self, row, value):
        self._write(row, "closed", value)

    def reopen(self, row):
        if self._cell(row, "closed"):
            self.set_closed(row, "")

    def _write(self, row, key, value):
        self.values.append((self._cell(row, "id"), key, value))

    def _current_rows(self):
        """Returns the row of each ID now: the Apps Script can delete rows meanwhile."""
        ids = self.worksheet.col_values(self.columns["id"] + 1)
        return {value: row for row, value in enumerate(ids, start=1) if value}

    def save(self):
        width = len(self.header) + len(self.new_headers)
        if width > self.worksheet.col_count:
            self.worksheet.add_cols(width - self.worksheet.col_count)
        rows = self._current_rows() if self.values or self.dropdowns else {}
        values = [
            {"range": rowcol_to_a1(1, index + 1), "values": [[title]]}
            for index, title in self.new_headers
        ]
        for id_, key, value in self.values:
            if id_ not in rows:
                self.lost += 1
                continue
            values.append(
                {
                    "range": rowcol_to_a1(rows[id_], self.columns[key] + 1),
                    "values": [[value]],
                }
            )
        if values:
            self.worksheet.batch_update(values)
        requests = [
            header_format(self.worksheet.id, index) for index, _ in self.new_headers
        ] + [
            self._dropdown(rows[id_], choices)
            for id_, choices in self.dropdowns
            if id_ in rows
        ]
        if requests:
            self.worksheet.spreadsheet.batch_update({"requests": requests})

    def _dropdown(self, row, choices):
        column = self.columns["decision"]
        return {
            "setDataValidation": {
                "range": {
                    "sheetId": self.worksheet.id,
                    "startRowIndex": row - 1,
                    "endRowIndex": row,
                    "startColumnIndex": column,
                    "endColumnIndex": column + 1,
                },
                "rule": {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [{"userEnteredValue": value} for value in choices],
                    },
                    "strict": True,
                    "showCustomUi": True,
                },
            }
        }
