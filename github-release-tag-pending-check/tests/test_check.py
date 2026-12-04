"""Tests of scripts/check.py: the decision (unit) and the script against a real git repository.

The repository is built in a temporary directory from the fixtures: the base
branch holds the release-please configuration and manifest, tags are created
or not, and a topic branch changes a workflow or not. The script runs as the
action runs it (python3 -I check.py).

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "check.py"
FIXTURES = HERE / "fixtures"
SPEC = importlib.util.spec_from_file_location("check", SCRIPT)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}
WORKFLOW = ".github/workflows/ci.yml"


class TagNameTest(unittest.TestCase):
    def test_root_package_without_component_is_v_version(self):
        self.assertEqual(check.tag_name({"packages": {".": {}}}, ".", "2.3.0"), "v2.3.0")

    def test_component_separator_and_v_follow_the_configuration(self):
        config = json.loads((FIXTURES / "monorepo" / "release-please-config.json").read_text(encoding="utf-8"))
        self.assertEqual(check.tag_name(config, "alpha-check", "1.2.0"), "alpha-check-v1.2.0")
        self.assertEqual(check.tag_name(config, "beta-tool", "0.4.1"), "beta-tool@0.4.1")
        self.assertEqual(check.tag_name(config, "gamma", "3.0.0"), "v3.0.0")

    def test_top_level_options_apply_to_every_package(self):
        config = {"include-v-in-tag": False, "component": "x", "tag-separator": "/", "packages": {".": {}}}
        self.assertEqual(check.tag_name(config, ".", "1.0.0"), "x/1.0.0")

    def test_pending_skips_existing_tags_and_unreleased_packages(self):
        config = {"packages": {"a": {"component": "a"}, "b": {"component": "b"}, "c": {"component": "c"}}}
        manifest = {"a": "1.0.0", "b": "2.0.0", "c": "0.0.0"}
        self.assertEqual(check.pending_tags(config, manifest, {"a-v1.0.0"}), [("b", "2.0.0", "b-v2.0.0")])

    def test_only_files_under_workflows_count(self):
        files = [".github/workflows/ci.yml", ".github/actionlint.yaml", "a/.github/workflows/x.yml", "README.md"]
        self.assertEqual(check.workflow_changes(files), [".github/workflows/ci.yml"])


class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True,
                              env={**os.environ, **GIT_ENV}).stdout

    def build(self, fixture, tags=()):
        """Base branch main with the fixture files and a workflow; tags on main; origin/main points at main."""
        self.git("init", "-q", "-b", "main")
        for item in (FIXTURES / fixture).iterdir():
            shutil.copy(item, Path(self.repo, item.name))
        Path(self.repo, WORKFLOW).parent.mkdir(parents=True)
        Path(self.repo, WORKFLOW).write_text("name: ci\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: start")
        for tag in tags:
            self.git("tag", tag)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "-c", "topic")

    def topic_change(self, name):
        path = Path(self.repo, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("changed\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def run_check(self, extra=()):
        output = Path(self.repo, ".git", "out")
        output.write_text("", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), f"--workspace={self.repo}", "--base-ref=main",
             f"--github-output={output}", *extra],
            capture_output=True, text=True, check=False, env={**os.environ, **GIT_ENV},
        )
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        return result.returncode, result.stdout, outputs

    def test_pending_tag_and_workflow_change_fails(self):
        self.build("single")
        self.topic_change(WORKFLOW)
        code, out, outputs = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("release v2.3.0 is pending (Release PR merged, tag not created yet); merge this pull request "
                      "after the tag exists", out)
        self.assertIn("gh release create <tag> --target", out)
        self.assertEqual(outputs["result"], "fail")
        self.assertEqual(json.loads(outputs["pending-tags"]), ["v2.3.0"])
        self.assertEqual(json.loads(outputs["workflow-files"]), [WORKFLOW])

    def test_pending_tag_without_workflow_change_passes(self):
        self.build("single")
        self.topic_change("src/app.txt")
        code, out, outputs = self.run_check()
        self.assertEqual((code, outputs["result"]), (0, "pass"))
        self.assertEqual(json.loads(outputs["pending-tags"]), ["v2.3.0"])

    def test_existing_tag_with_workflow_change_passes(self):
        self.build("single", tags=["v2.3.0"])
        self.topic_change(WORKFLOW)
        code, _out, outputs = self.run_check()
        self.assertEqual((code, outputs["result"]), (0, "pass"))
        self.assertEqual(json.loads(outputs["pending-tags"]), [])

    def test_a_release_pr_that_touches_no_workflow_passes_by_the_same_rule(self):
        self.build("single")
        self.topic_change("CHANGELOG.md")
        self.topic_change(".release-please-manifest.json")
        code, _out, outputs = self.run_check()
        self.assertEqual((code, outputs["result"]), (0, "pass"))

    def test_a_branch_named_like_a_release_pr_is_not_exempt(self):
        self.build("single")
        self.git("switch", "-q", "-c", "release-please--branches--main")
        self.topic_change(WORKFLOW)
        code, out, outputs = self.run_check()
        self.assertEqual((code, outputs["result"]), (1, "fail"))
        self.assertNotIn("exempt", out)

    def test_the_head_ref_argument_no_longer_exists(self):
        self.build("single")
        code, _out, _outputs = self.run_check(extra=("--head-ref=release-please--branches--main",))
        self.assertEqual(code, 2)

    def test_monorepo_with_component_tags_reports_only_the_missing_ones(self):
        self.build("monorepo", tags=["alpha-check-v1.2.0", "v3.0.0"])
        self.topic_change(WORKFLOW)
        code, out, outputs = self.run_check()
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(outputs["pending-tags"]), ["beta-tool@0.4.1"])
        self.assertIn("release beta-tool@0.4.1 is pending", out)

    def test_monorepo_all_tags_present_passes(self):
        self.build("monorepo", tags=["alpha-check-v1.2.0", "beta-tool@0.4.1", "v3.0.0"])
        self.topic_change(WORKFLOW)
        self.assertEqual(self.run_check()[0], 0)

    def test_manifest_is_read_at_the_base_not_the_topic(self):
        self.build("single", tags=["v2.3.0"])
        Path(self.repo, ".release-please-manifest.json").write_text('{".": "9.9.9"}\n', encoding="utf-8")
        self.topic_change(WORKFLOW)
        self.assertEqual(self.run_check()[0], 0)

    def test_changed_files_input_replaces_git_diff(self):
        self.build("single")
        self.topic_change("src/app.txt")
        code, _out, outputs = self.run_check(extra=[f"--changed-files=README.md\n{WORKFLOW}"])
        self.assertEqual((code, outputs["result"]), (1, "fail"))

    def test_merge_base_diff_ignores_changes_that_landed_on_the_base(self):
        self.build("single")
        self.topic_change("src/app.txt")
        self.git("switch", "-q", "main")
        Path(self.repo, WORKFLOW).write_text("name: ci2\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "ci: landed on main")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("switch", "-q", "topic")
        code, _out, outputs = self.run_check()
        self.assertEqual((code, outputs["result"]), (0, "pass"))

    def test_missing_base_branch_is_an_error(self):
        self.build("single")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertEqual(self.run_check()[0], 1)

    def test_dry_run_reads_the_workspace_and_never_fails(self):
        self.build("monorepo")
        self.topic_change(WORKFLOW)
        code, out, outputs = self.run_check(extra=["--dry-run=true"])
        self.assertEqual((code, outputs["result"]), (0, "skip"))
        self.assertIn("alpha-check-v1.2.0, beta-tool@0.4.1, v3.0.0", out)

    def test_invalid_inputs_fail_before_any_read(self):
        self.build("single")
        for extra in (["--dry-run=maybe"], ["--manifest-file=../x"], ["--head-sha=abc"], ["--path=/etc"]):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_check(extra=extra)[0], 1)


if __name__ == "__main__":
    unittest.main()
