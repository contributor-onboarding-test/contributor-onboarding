import unittest
from datetime import datetime, timezone

from onboarding import lock

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


class FakeSpreadsheet:
    def __init__(self, *values):
        self.metadata = [
            {"metadataKey": lock.KEY, "metadataValue": value} for value in values
        ]
        self.requests = []

    def fetch_sheet_metadata(self, params):
        return {"developerMetadata": self.metadata}

    def batch_update(self, body):
        self.requests.extend(body["requests"])


class TestLock(unittest.TestCase):
    def test_holder(self):
        for values, expected in (
            ((), None),
            (("cleanup 2026-11-30T11:30:00.000Z",), "cleanup"),
            (("workflow 2026-11-30T11:59:00+00:00",), "workflow"),
            (("cleanup 2026-11-30T10:00:00.000Z",), None),
            (("cleanup not-a-date",), None),
        ):
            with self.subTest(values=values):
                self.assertEqual(lock.holder(FakeSpreadsheet(*values), NOW), expected)

    def test_acquire(self):
        spreadsheet = FakeSpreadsheet("cleanup 2026-11-30T11:30:00.000Z")
        self.assertFalse(lock.acquire(spreadsheet, NOW))
        self.assertEqual(spreadsheet.requests, [])

        with self.subTest("a stale lock is replaced"):
            spreadsheet = FakeSpreadsheet("cleanup 2026-11-30T09:00:00.000Z")
            self.assertTrue(lock.acquire(spreadsheet, NOW))
            delete, create = spreadsheet.requests
            self.assertEqual(
                delete["deleteDeveloperMetadata"]["dataFilter"],
                {"developerMetadataLookup": {"metadataKey": lock.KEY}},
            )
            metadata = create["createDeveloperMetadata"]["developerMetadata"]
            self.assertEqual(
                metadata["metadataValue"], "workflow 2026-11-30T12:00:00+00:00"
            )
            self.assertEqual(metadata["visibility"], "DOCUMENT")
            self.assertEqual(metadata["location"], {"spreadsheet": True})
