import re
import unicodedata
from datetime import date

from . import settings
from .github import NotFound

# Only the link of the pull request itself, as the Form asks for it.
PR_URL = re.compile(
    r"^https://github\.com/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)/pull/(?P<number>\d+)/?$"
)
PR_URL_EXAMPLE = "https://github.com/openwisp/<repository>/pull/123"
WEDNESDAY = 2
MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
HTML_TAG = re.compile(r"<[^>]*>")


def normalize_name(name):
    name = unicodedata.normalize("NFKD", name or "")
    name = "".join(char for char in name if not unicodedata.combining(char))
    return " ".join(name.casefold().split())


def visible_text(text):
    """Returns the text as GitHub shows it, so a linked word still matches."""
    text = HTML_TAG.sub(" ", MARKDOWN_LINK.sub(r"\1", text or ""))
    return " ".join(text.casefold().split())


def check_account(github, application):
    username = application["username"]
    try:
        user = github.user(username)
    except NotFound:
        return [f'GitHub user "{username}" does not exist']
    errors = []
    name = normalize_name(user.get("name"))
    if not name:
        errors.append(
            "the Name on your GitHub profile is empty, set it to your Full Name"
        )
    elif name != normalize_name(application["name"]):
        errors.append("the Name on your GitHub profile does not match your Full Name")
    text = visible_text(settings.OWNERSHIP_TEXT)
    bio = visible_text(user.get("bio"))
    if text not in bio and text not in visible_text(github.profile_readme(username)):
        errors.append(
            f'"{settings.OWNERSHIP_TEXT}" is missing from your GitHub bio '
            "and profile README"
        )
    return errors


def check_membership(github, application):
    org = settings.MEMBERSHIP_ORG
    membership = github.membership(org, application["username"])
    if membership is None:
        return []
    if membership["state"] == "pending":
        return [
            f"you already have a pending invitation to {org}: accept it at "
            f"https://github.com/orgs/{org}/invitation"
        ]
    return [f"you are already a member of {org}"]


def check_stars(github, application):
    prefix = f"{settings.GITHUB_ORG}/"
    try:
        names = list(github.starred_repos(application["username"]))
    except NotFound:
        return []
    starred = {name.removeprefix(prefix) for name in names if name.startswith(prefix)}
    if not starred:
        return [
            "no starred OpenWISP repositories are visible: "
            "your GitHub profile must be public"
        ]
    errors = []
    if len(starred) < settings.MIN_STARS:
        errors.append(
            f"you starred {len(starred)} OpenWISP repositories, "
            f"at least {settings.MIN_STARS} are required"
        )
    missing = [repo for repo in settings.REQUIRED_STARS if repo not in starred]
    if missing:
        errors.append(f"these repositories are not starred: {', '.join(missing)}")
    return errors


def check_pull_requests(github, application):
    errors = []
    seen = set()
    username = application["username"].casefold()
    for field in ("pr1", "pr2", "pr3"):
        url = application[field].strip()
        label = f"PR {field[-1]}"
        match = PR_URL.match(url)
        if not match or match["owner"] != settings.GITHUB_ORG:
            errors.append(f"{label} must be a link like {PR_URL_EXAMPLE}")
            continue
        key = (match["repo"], match["number"])
        if key in seen:
            errors.append(f"{label} is a duplicate of another PR")
            continue
        seen.add(key)
        try:
            pull = github.pull_request(*match.group("owner", "repo", "number"))
        except NotFound:
            errors.append(f"{label} does not exist")
            continue
        if not pull.get("merged"):
            errors.append(f"{label} is not merged")
        if pull["user"]["login"].casefold() != username:
            errors.append(f"{label} was not opened by you")
        if field == "pr3":
            if match["repo"] not in settings.NETWORKING_REPOS:
                errors.append(f"{label} is not in a networking module")
            if not pull["title"].lower().startswith(settings.NETWORKING_PREFIXES):
                errors.append(
                    f"{label} title does not start with [fix], [change] or [feature]"
                )
    return errors


def check_meetings(application):
    """Attendance cannot be verified, so only the dates are: the weekly meetings are held on Wednesdays."""
    errors = []
    dates = [application["meeting1"], application["meeting2"]]
    for number, day in enumerate(dates, start=1):
        if day is None:
            errors.append(f"weekly meeting {number} is not a date")
        elif day.weekday() != WEDNESDAY:
            errors.append(
                f"weekly meeting {number} on {day:%d %B %Y} is a {day:%A}, "
                "but the meetings are on Wednesdays"
            )
        elif day > date.today():
            errors.append(f"weekly meeting {number} on {day:%d %B %Y} is in the future")
    if dates[0] is not None and dates[0] == dates[1]:
        errors.append("the two weekly meetings have the same date")
    return errors


def run_checks(github, application):
    """Returns the reasons the application fails for each check which ran.

    The other checks do not run for an existing member. Raises
    TemporaryError when GitHub cannot be reached.
    """
    if settings.SKIP_MEMBERSHIP_CHECK:
        membership = []
    else:
        membership = check_membership(github, application)
    if membership:
        return {"membership": membership}
    return {
        "membership": membership,
        "account": check_account(github, application),
        "stars": check_stars(github, application),
        "pull_requests": check_pull_requests(github, application),
        "meetings": check_meetings(application),
    }


def validate(github, application):
    """Returns the reasons the application fails; an empty list means it passed."""
    return [
        error for errors in run_checks(github, application).values() for error in errors
    ]
