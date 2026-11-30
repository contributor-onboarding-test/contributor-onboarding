import unittest
from datetime import date
from unittest import mock

from onboarding import settings
from onboarding.checks import normalize_name, run_checks
from onboarding.github import NotFound, TemporaryError

STARS = [f"openwisp/{repo}" for repo in settings.REQUIRED_STARS] + [
    f"openwisp/extra-{index}" for index in range(14)
]


def validate(github, application):
    """Returns the reasons the application fails; an empty list means it passed."""
    return [
        error for errors in run_checks(github, application).values() for error in errors
    ]


class FakeGitHub:
    def __init__(self, **overrides):
        self.users = {
            "dee077": {"name": "Deepanshu Sahu", "bio": "Contributing to OpenWISP"}
        }
        self.readmes = {}
        self.stars = {"dee077": STARS}
        self.pulls = {
            ("openwisp-users", "1"): {
                "merged": True,
                "user": {"login": "dee077"},
                "title": "[docs] Fixed typo",
            },
            ("openwisp-utils", "2"): {
                "merged": True,
                "user": {"login": "dee077"},
                "title": "[qa] Fixed lint",
            },
            ("openwisp-controller", "3"): {
                "merged": True,
                "user": {"login": "dee077"},
                "title": "[fix] Fixed command status",
            },
        }
        self.members = set()
        self.pending_invites = set()
        self.owners = set()
        self.ids = {"dee077": 1}
        self.user_teams = {}
        self.invited = []
        self.removed = []
        self.invite_error = None
        self.removal_error = None
        self.__dict__.update(overrides)

    def membership(self, org, username):
        if username in self.pending_invites:
            return {"state": "pending", "role": "member"}
        if username in self.members:
            role = "admin" if username in self.owners else "member"
            return {"state": "active", "role": role}
        return None

    def login(self, user_id):
        for username, value in self.ids.items():
            if str(value) == str(user_id):
                return username
        raise NotFound(user_id)

    def organization_id(self, org):
        return "ORG_ID"

    def teams(self, org, username):
        return self.user_teams.get(username, ["community"])

    def remove_member(self, org, username):
        if self.removal_error:
            raise self.removal_error
        self.removed.append((org, username))
        self.members.discard(username)
        self.pending_invites.discard(username)

    def invite(self, org, team, username):
        if self.invite_error:
            raise self.invite_error
        self.invited.append((org, team, username))

    def user(self, username):
        if username not in self.users:
            raise NotFound(username)
        return {"id": self.ids.get(username, 0), **self.users[username]}

    def profile_readme(self, username):
        return self.readmes.get(username, "")

    def starred_repos(self, username):
        if username not in self.users:
            raise NotFound()
        yield from self.stars.get(username, [])

    def pull_request(self, owner, repo, number):
        if (repo, number) not in self.pulls:
            raise NotFound(repo)
        return self.pulls[(repo, number)]


def application(**overrides):
    data = {
        "name": "Deepanshu Sahu",
        "email": "d@example.com",
        "username": "dee077",
        "pr1": "https://github.com/openwisp/openwisp-users/pull/1",
        "pr2": "https://github.com/openwisp/openwisp-utils/pull/2/",
        "pr3": "https://github.com/openwisp/openwisp-controller/pull/3",
        "meeting1": date(2026, 11, 4),
        "meeting2": date(2026, 11, 18),
    }
    data.update(overrides)
    return data


class TestChecks(unittest.TestCase):
    def test_valid_application(self):
        self.assertEqual(validate(FakeGitHub(), application()), [])

    def test_name(self):
        with self.subTest("case, spaces and accents are ignored"):
            self.assertEqual(normalize_name("  josé  DA silva "), "jose da silva")

        with self.subTest("a partial name fails"):
            github = FakeGitHub(users={"dee077": {"name": "Deepanshu", "bio": ""}})
            github.readmes["dee077"] = "Contributing to OpenWISP"
            self.assertEqual(
                validate(github, application()),
                ["the Name on your GitHub profile does not match your Full Name"],
            )

        for name in (None, "", "   "):
            with self.subTest("an empty GitHub name fails", name=name):
                github = FakeGitHub(
                    users={"dee077": {"name": name, "bio": "Contributing to OpenWISP"}}
                )
                self.assertEqual(
                    validate(github, application()),
                    [
                        "the Name on your GitHub profile is empty, set it to your Full Name"
                    ],
                )

    def test_ownership_text(self):
        github = FakeGitHub(users={"dee077": {"name": "Deepanshu Sahu", "bio": ""}})

        with self.subTest("missing from bio and README"):
            self.assertEqual(
                validate(github, application()),
                [
                    '"Contributing to OpenWISP" is missing from your GitHub bio '
                    "and profile README"
                ],
            )

        with self.subTest("the README is enough"):
            github.readmes["dee077"] = "Hi! contributing to openwisp"
            self.assertEqual(validate(github, application()), [])

        for readme in (
            "I'm currently contributing to [OpenWisp](https://github.com/openwisp)",
            'Contributing to <a href="https://github.com/openwisp">OpenWISP</a>',
            "Contributing\n  to   OpenWISP",
        ):
            with self.subTest("links, tags and line breaks are ignored", readme=readme):
                github.readmes["dee077"] = readme
                self.assertEqual(validate(github, application()), [])

        with self.subTest("a link target alone does not count"):
            github.readmes["dee077"] = (
                "[docs](https://example.com/contributing-to-openwisp)"
            )
            self.assertEqual(len(validate(github, application())), 1)

    def test_unknown_user(self):
        github = FakeGitHub(users={})
        self.assertIn(
            'GitHub user "dee077" does not exist', validate(github, application())
        )

    @mock.patch.object(settings, "SKIP_MEMBERSHIP_CHECK", True)
    def test_skipped_membership_check(self):
        self.assertEqual(validate(FakeGitHub(members={"dee077"}), application()), [])

    @mock.patch.object(settings, "SKIP_MEMBERSHIP_CHECK", False)
    def test_already_member(self):
        github = FakeGitHub(members={"dee077"})
        self.assertEqual(
            validate(github, application()),
            [f"you are already a member of {settings.MEMBERSHIP_ORG}"],
        )

    @mock.patch.object(settings, "SKIP_MEMBERSHIP_CHECK", False)
    def test_pending_invitation(self):
        github = FakeGitHub(pending_invites={"dee077"})
        org = settings.MEMBERSHIP_ORG
        self.assertEqual(
            validate(github, application()),
            [
                f"you already have a pending invitation to {org}: accept it at "
                f"https://github.com/orgs/{org}/invitation"
            ],
        )

    def test_stars(self):
        with self.subTest("a private profile shows no stars"):
            errors = validate(FakeGitHub(stars={}), application())
            self.assertEqual(
                errors,
                [
                    "no starred OpenWISP repositories are visible: "
                    "your GitHub profile must be public"
                ],
            )

        with self.subTest("too few and missing required repositories"):
            github = FakeGitHub(stars={"dee077": ["openwisp/netjsonconfig"]})
            errors = validate(github, application())
            self.assertIn(
                "you starred 1 OpenWISP repositories, at least 20 are required",
                errors,
            )
            self.assertTrue(errors[1].startswith("these repositories are not starred"))
            self.assertNotIn("netjsonconfig", errors[1])

        with self.subTest("stars outside OpenWISP do not count"):
            github = FakeGitHub(stars={"dee077": STARS[:19] + ["other/repo"]})
            self.assertIn(
                "you starred 19 OpenWISP repositories, at least 20 are required",
                validate(github, application()),
            )

    def test_pull_requests(self):
        cases = (
            (
                {"pr1": "https://github.com/other/openwisp-users/pull/1"},
                "PR 1 must be a link like https://github.com/openwisp/<repository>/pull/123",
            ),
            (
                {"pr2": "not a link"},
                "PR 2 must be a link like https://github.com/openwisp/<repository>/pull/123",
            ),
            ({"pr2": application()["pr1"]}, "PR 2 is a duplicate of another PR"),
            (
                {"pr1": "https://github.com/openwisp/openwisp-users/pull/9"},
                "PR 1 does not exist",
            ),
        )
        for overrides, error in cases:
            with self.subTest(error):
                self.assertIn(error, validate(FakeGitHub(), application(**overrides)))

        for link in (
            "http://github.com/openwisp/openwisp-users/pull/1",
            "https://github.com/openwisp/openwisp-users/pull/1/files",
            "https://github.com/openwisp/openwisp-users/pull/1?tab=commits",
            "https://github.com/openwisp/openwisp-users/pull/1#issuecomment-1",
            "https://github.com/openwisp/openwisp-users/pulls/1",
            "https://github.com/openwisp/openwisp-users/issues/1",
        ):
            with self.subTest(
                "only the link of the pull request is accepted", link=link
            ):
                self.assertIn(
                    "PR 1 must be a link like "
                    "https://github.com/openwisp/<repository>/pull/123",
                    validate(FakeGitHub(), application(pr1=link)),
                )

        with self.subTest("not merged and not opened by the applicant"):
            github = FakeGitHub()
            github.pulls[("openwisp-users", "1")] = {
                "merged": False,
                "user": {"login": "someone"},
                "title": "[fix] x",
            }
            errors = validate(github, application())
            self.assertEqual(
                errors, ["PR 1 is not merged", "PR 1 was not opened by you"]
            )

        with self.subTest("the networking PR needs a module and a prefix"):
            github = FakeGitHub()
            github.pulls[("openwisp-utils", "3")] = {
                "merged": True,
                "user": {"login": "DEE077"},
                "title": "[docs] Updated docs",
            }
            errors = validate(
                github,
                application(pr3="https://github.com/openwisp/openwisp-utils/pull/3"),
            )
            self.assertEqual(
                errors,
                [
                    "PR 3 is not in a networking module",
                    "PR 3 title does not start with [fix], [change] or [feature]",
                ],
            )

    def test_meetings(self):
        cases = (
            (
                {"meeting1": date(2026, 11, 3)},
                "weekly meeting 1 on 03 November 2026 is a Tuesday, "
                "but the meetings are on Wednesdays",
            ),
            ({"meeting2": None}, "weekly meeting 2 is not a date"),
            (
                {"meeting2": date(2026, 11, 4)},
                "the two weekly meetings have the same date",
            ),
            (
                {"meeting2": date(2099, 11, 4)},
                "weekly meeting 2 on 04 November 2099 is in the future",
            ),
        )
        for overrides, error in cases:
            with self.subTest(error):
                self.assertEqual(
                    validate(FakeGitHub(), application(**overrides)), [error]
                )

    def test_temporary_error_is_raised(self):
        class BrokenGitHub(FakeGitHub):
            def user(self, username):
                raise TemporaryError("rate limited")

        with self.assertRaises(TemporaryError):
            validate(BrokenGitHub(), application())
