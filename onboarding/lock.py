"""The lock shared with cleanUp() of the Apps Script, which deletes rows."""

from datetime import datetime, timedelta

KEY = "onboarding-lock"
STALE = timedelta(hours=1)


def holder(spreadsheet, now):
    """Returns who holds the lock, or None; a lock older than STALE is ignored."""
    metadata = spreadsheet.fetch_sheet_metadata({"fields": "developerMetadata"})
    for item in metadata.get("developerMetadata", []):
        if item.get("metadataKey") != KEY:
            continue
        owner, _, since = item.get("metadataValue", "").partition(" ")
        try:
            started = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            continue
        if now - started < STALE:
            return owner
    return None


def acquire(spreadsheet, now):
    """Returns False when the cleanup holds the lock."""
    if holder(spreadsheet, now) == "cleanup":
        return False
    release(spreadsheet)
    spreadsheet.batch_update(
        {
            "requests": [
                {
                    "createDeveloperMetadata": {
                        "developerMetadata": {
                            "metadataKey": KEY,
                            "metadataValue": f"workflow {now.isoformat()}",
                            "location": {"spreadsheet": True},
                            "visibility": "DOCUMENT",
                        }
                    }
                }
            ]
        }
    )
    return True


def release(spreadsheet):
    spreadsheet.batch_update(
        {
            "requests": [
                {
                    "deleteDeveloperMetadata": {
                        "dataFilter": {"developerMetadataLookup": {"metadataKey": KEY}}
                    }
                }
            ]
        }
    )
