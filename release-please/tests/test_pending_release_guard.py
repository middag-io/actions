"""Tests of scripts/pending_release_guard.py. Standard library only, no network.

The GitHub API is replaced by a table of answers (fixtures/guard/api.json: one
merged Release PR labelled pending, one package released, workflows identical
at its merge commit and at the branch tip). Each test changes the table.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

import pending_release_guard as guard  # noqa: E402

with open(os.path.join(HERE, "fixtures", "guard", "api.json"), encoding="utf-8") as handle:
    TABLE = json.load(handle)
REPO = "o/r"
MERGE = "m" * 40
TIP = "t" * 40
CI_AT_TIP = f"repos/{REPO}/contents/.github/workflows?ref={TIP}"
PULLS = f"repos/{REPO}/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=100&page=1"
CI_AT_MERGE = f"repos/{REPO}/contents/.github/workflows?ref={MERGE}"
TAG = f"repos/{REPO}/git/matching-refs/tags/alpha-check-v1.1.0"


def fake(table):
    calls = []

    def api(path):
        calls.append(path)
        if path not in table:
            raise AssertionError(f"unexpected API call: {path}")
        return table[path]

    api.calls = calls
    return api


def tip_files(*files):
    return [{"name": name, "type": "file", "sha": sha} for name, sha in files]


def run_check(table):
    return guard.check(fake(table), REPO, "", "release-please-config.json", ".release-please-manifest.json")


class RuleTest(unittest.TestCase):
    def setUp(self):
        self.table = copy.deepcopy(TABLE)

    def test_identical_workflows_do_not_block(self):
        self.assertEqual(run_check(self.table), [])

    def test_a_modified_workflow_blocks_and_the_error_names_tag_sha_files_and_recovery(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        (message,) = run_check(self.table)
        self.assertIn("release alpha-check-v1.1.0 cannot be created", message)
        self.assertIn(MERGE, message)
        self.assertIn(".github/workflows/ci.yml (modified)", message)
        self.assertNotIn("release.yml", message)
        self.assertIn("a maintainer creates the release in the GitHub UI (or gh release create alpha-check-v1.1.0 "
                      f"--target {MERGE} with their own token), then re-runs this workflow; release-please then finds "
                      "the tag and continues", message)

    def test_a_deleted_workflow_blocks(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a1"))
        (message,) = run_check(self.table)
        self.assertIn(".github/workflows/release.yml (deleted or renamed)", message)

    def test_a_renamed_workflow_blocks_through_the_old_name(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a1"), ("publish.yml", "b1"))
        (message,) = run_check(self.table)
        self.assertIn("release.yml (deleted or renamed)", message)

    def test_an_added_workflow_never_blocks(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a1"), ("release.yml", "b1"), ("new.yml", "c1"))
        self.assertEqual(run_check(self.table), [])

    def test_a_workflow_directory_absent_at_the_merge_commit_never_blocks(self):
        self.table[CI_AT_MERGE] = None
        self.assertEqual(run_check(self.table), [])

    def test_a_changed_workflow_with_every_tag_present_is_ignored(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        self.table[TAG] = [{"ref": "refs/tags/alpha-check-v1.1.0"}]
        self.assertEqual(run_check(self.table), [])

    def test_a_longer_tag_with_the_same_prefix_is_not_the_tag(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        self.table[TAG] = [{"ref": "refs/tags/alpha-check-v1.1.0-rc.1"}]
        self.assertEqual(len(run_check(self.table)), 1)

    def test_only_packages_whose_version_changed_are_released(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        (message,) = run_check(self.table)
        self.assertNotIn("beta-check", message)

    def test_an_unmerged_or_unlabelled_pull_request_is_ignored(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        pulls = self.table[PULLS]
        pulls[0]["merged_at"] = None
        self.assertEqual(run_check(self.table), [])
        pulls[0]["merged_at"] = "2030-01-01T00:00:00Z"
        pulls[0]["labels"] = [{"name": "autorelease: tagged"}]
        self.assertEqual(run_check(self.table), [])

    def test_the_pull_requests_come_from_the_pulls_api_not_the_issues_api(self):
        api = fake(self.table)
        guard.check(api, REPO, "", "c.json", "m.json")
        self.assertTrue(any(call.startswith(f"repos/{REPO}/pulls?") for call in api.calls))
        self.assertFalse([call for call in api.calls if "/issues" in call])

    def test_no_pending_pull_request_makes_no_workflow_call(self):
        self.table[PULLS] = []
        api = fake(self.table)
        self.assertEqual(guard.check(api, REPO, "", "c.json", "m.json"), [])
        self.assertFalse([call for call in api.calls if "contents" in call])

    def test_undeterminable_tags_warn_and_do_not_block(self):
        self.table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        self.table[f"repos/{REPO}/commits/{MERGE}"] = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(run_check(self.table), [])
        self.assertIn("::warning::", out.getvalue())

    def test_tag_naming_follows_the_release_please_options(self):
        config = {"packages": {".": {}, "a": {"component": "a", "include-v-in-tag": False, "tag-separator": "@"},
                               "b": {"component": "b", "include-component-in-tag": False}}}
        self.assertEqual(guard.tag_name(config, ".", "1.0.0"), "v1.0.0")
        self.assertEqual(guard.tag_name(config, "a", "1.0.0"), "a@1.0.0")
        self.assertEqual(guard.tag_name(config, "b", "1.0.0"), "v1.0.0")


class RunTest(unittest.TestCase):
    def args(self, *extra):
        return guard.build_parser().parse_args([f"--repo={REPO}", *extra])

    def run_guard(self, *extra, table=None, summary=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = guard.run(self.args(*extra), api=fake(table if table is not None else {}))
        return code, out.getvalue()

    def test_dry_run_and_off_make_no_api_call(self):
        code, out = self.run_guard("--dry-run=true")
        self.assertEqual(code, 0)
        self.assertIn("dry run: would look for merged release pull requests", out)
        code, out = self.run_guard("--enabled=false")
        self.assertEqual(code, 0)
        self.assertIn("guard is off", out)

    def test_blocked_run_fails_with_an_error_annotation_and_a_summary(self):
        table = copy.deepcopy(TABLE)
        table[CI_AT_TIP] = tip_files(("ci.yml", "a2"), ("release.yml", "b1"))
        with tempfile.TemporaryDirectory() as tmp:
            summary = os.path.join(tmp, "summary.md")
            code, out = self.run_guard(f"--summary-file={summary}", table=table)
            with open(summary, encoding="utf-8") as handle:
                text = handle.read()
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("::error::release alpha-check-v1.1.0 cannot be created"))
        self.assertIn("## Release blocked by a workflow change", text)

    def test_clean_run_passes(self):
        code, out = self.run_guard(table=copy.deepcopy(TABLE))
        self.assertEqual(code, 0)
        self.assertIn("no pending release is blocked", out)

    def test_invalid_inputs_fail_before_any_call(self):
        for extra in (["--enabled=yes"], ["--dry-run=1"], ["--target-branch=../x"], ["--config-file=/etc/x"],
                      ["--manifest-file=a/../../b"]):
            with self.subTest(extra=extra):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = guard.main([f"--repo={REPO}", *extra])
                self.assertEqual(code, 1)
                self.assertIn("::error::", out.getvalue())


if __name__ == "__main__":
    unittest.main()
