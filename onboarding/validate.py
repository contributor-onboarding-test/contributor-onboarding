import json
import os
import sys
from collections import Counter
from datetime import date, datetime, timezone

import gspread

from . import lock, safe, settings
from .checks import run_checks
from .github import GitHub, InviteError, NotFound, RemovalError, TemporaryError
from .members import Members, open_members, removal_blocker
from .sheet import Sheet


def check_revocations(sheet, members, github, today, counts, dry_run):
    """Removes the invitation or the membership of rows set to Revoke."""
    revoked = set()
    for row, username in sheet.revocations():
        try:
            membership = github.membership(settings.MEMBERSHIP_ORG, username)
            active = membership is not None and membership["state"] == "active"
            reason = removal_blocker(github, username, membership) if active else None
            github_id = str(github.user(username)["id"]) if active else None
        except TemporaryError:
            counts["retry"] += 1
            continue
        if reason:
            sheet.set_email_status(row, f"{settings.FAILED} cannot revoke: {reason}")
            counts["revocations failed"] += 1
            continue
        if dry_run:
            counts["to revoke"] += 1
            continue
        if membership is not None:
            try:
                github.remove_member(settings.MEMBERSHIP_ORG, username)
            except NotFound:
                pass
            except TemporaryError:
                counts["retry"] += 1
                continue
            except RemovalError as error:
                sheet.set_email_status(row, f"{settings.FAILED} {error}")
                counts["revocations failed"] += 1
                continue
            sheet.set_email_status(row, settings.PENDING)
            counts["emails queued"] += 1
        if active:
            members.revoke(github_id, today)
        sheet.set_invite_status(row, settings.REVOKED)
        sheet.reopen(row)
        revoked.add(row)
        counts["revoked"] += 1
    return revoked


def invite(sheet, github, row, username, counts):
    try:
        github.invite(settings.MEMBERSHIP_ORG, settings.TEAM, username)
    except TemporaryError:
        counts["retry"] += 1
        return
    except InviteError as error:
        sheet.set_email_status(row, f"{settings.FAILED} {error}")
        counts["invites failed"] += 1
        return
    sheet.set_email_status(row, settings.PENDING)
    sheet.set_invite_status(row, settings.INVITED)
    sheet.reopen(row)
    sheet.set_member_dropdown(row)
    counts["invited"] += 1
    counts["emails queued"] += 1


def check_invites(sheet, members, github, today, counts, skip=()):
    """Records who joined, so the weekly review checks their activity."""
    for row, applicant in sheet.invited():
        if row in skip:
            continue
        try:
            membership = github.membership(
                settings.MEMBERSHIP_ORG, applicant["username"]
            )
            if membership and membership["state"] == "active":
                github_id = str(github.user(applicant["username"])["id"])
        except TemporaryError:
            counts["retry"] += 1
            continue
        if membership is None:
            sheet.set_invite_status(row, settings.EXPIRED)
            counts["invites expired"] += 1
        elif membership["state"] == "active":
            sheet.set_invite_status(row, settings.JOINED)
            sheet.set_member_dropdown(row)
            counts["joined"] += 1
            if github_id in members.ids():
                members.rejoin(github_id, today)
            else:
                members.add(
                    {
                        "github_id": github_id,
                        **applicant,
                        "joined": today.isoformat(),
                    }
                )


def run(sheet, github, dry_run=False, today=None):
    spreadsheet = sheet.worksheet.spreadsheet
    members = Members(open_members(spreadsheet, create=False))
    today = today or date.today()
    counts = Counter()
    revoked = check_revocations(sheet, members, github, today, counts, dry_run)
    check_invites(sheet, members, github, today, counts, skip=revoked)
    for row, application in sheet.pending():
        counts["pending"] += 1
        try:
            results = run_checks(github, application)
        except TemporaryError:
            counts["retry"] += 1
            continue
        errors = [error for check in results.values() for error in check]
        sheet.set_result(row, errors, results.get("stars"))
        counts["failed" if errors else "passed"] += 1
        if errors:
            counts["emails queued"] += 1
        # Only the number of rows failing each check is logged, never which.
        for name, check_errors in results.items():
            if check_errors:
                counts[f"failed {name}"] += 1
    for row, accepted, passed, username in sheet.decided():
        if not accepted:
            sheet.set_email_status(row, settings.PENDING)
            counts["emails queued"] += 1
        elif not passed:
            # Only an application which passed every check is invited.
            counts["accepted without passing"] += 1
        elif dry_run:
            counts["to invite"] += 1
        else:
            invite(sheet, github, row, username, counts)
    for row, username in sheet.reaccepted():
        if dry_run:
            counts["to invite"] += 1
        else:
            invite(sheet, github, row, username, counts)
    for row in sheet.closable():
        sheet.set_closed(row, today.isoformat())
        counts["closed"] += 1
    if not dry_run:
        sheet.save()
        members.save(spreadsheet)
    return counts


def open_spreadsheet():
    client = gspread.service_account_from_dict(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT"])
    )
    return client.open_by_key(os.environ["SHEET_ID"])


def main():
    dry_run = os.environ.get("DRY_RUN", "").lower() in ("1", "true")
    github = GitHub(
        token=os.environ.get("GITHUB_TOKEN"),
        membership_token=os.environ.get("MEMBERSHIP_TOKEN"),
    )
    spreadsheet = open_spreadsheet()
    if not dry_run and not lock.acquire(spreadsheet, datetime.now(timezone.utc)):
        print("The cleanup of the Apps Script is running: try again later")
        return 0
    try:
        return report(spreadsheet, github, dry_run)
    finally:
        if not dry_run:
            lock.release(spreadsheet)


def report(spreadsheet, github, dry_run):
    # Logs show counts only: the applications contain personal data.
    print("Reading the Sheet")
    sheet = Sheet(spreadsheet.worksheet(settings.WORKSHEET))
    print(f"Applications: {max(len(sheet.rows) - 1, 0)}")
    if settings.SKIP_MEMBERSHIP_CHECK:
        print("The membership check is skipped")
    counts = run(sheet, github, dry_run=dry_run)
    print(f"Checked: {counts['pending']}")
    print(
        f"passed: {counts['passed']}, failed: {counts['failed']}, "
        f"retry next run: {counts['retry']}"
    )
    for name in ("membership", "account", "stars", "pull_requests", "meetings"):
        print(f"failed {name.replace('_', ' ')} check: {counts[f'failed {name}']}")
    if dry_run:
        print(f"to invite: {counts['to invite']}")
    else:
        print(
            f"invited: {counts['invited']}, invites failed: {counts['invites failed']}"
        )
    print(f"accepted without passing the checks: {counts['accepted without passing']}")
    print(f"emails queued: {counts['emails queued']}")
    print(f"joined: {counts['joined']}, invites expired: {counts['invites expired']}")
    revoked = "to revoke" if dry_run else "revoked"
    print(
        f"{revoked}: {counts[revoked]}, "
        f"revocations failed: {counts['revocations failed']}"
    )
    print(f"closed: {counts['closed']}")
    if dry_run:
        print("Dry run: nothing was written to the Sheet")
    else:
        print(
            f"Written to the Sheet: {len(sheet.values) - sheet.lost} cells, "
            f"{len(sheet.dropdowns)} Decision dropdowns"
        )
        if sheet.lost:
            print(f"Rows removed during the run, not written: {sheet.lost}")
    return 0


if __name__ == "__main__":
    sys.exit(safe.run(main))
