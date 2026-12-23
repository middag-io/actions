"""Tests of scripts/bc.py: inputs, baseline resolution, mode, the @api filter and the run.

The unit tests use recorded roave output and temporary git repositories. The
end-to-end test installs roave and runs it on the fixtures under
fixtures/bc/; it is skipped, with a message, only when php or composer is
missing.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import bc  # noqa: E402

FIXTURES = HERE / "fixtures" / "bc"
API_BREAK_OUTPUT = (FIXTURES / "roave-output-api-break.md").read_text(encoding="utf-8")
INTERNAL_CHANGE_OUTPUT = (FIXTURES / "roave-output-internal-change.md").read_text(encoding="utf-8")
GIT = ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false"]
NAMESPACE = "Fixture\\Bc\\"
API = {NAMESPACE + "Greeter"}


def git(repo, *args):
    result = subprocess.run([*GIT, "-C", str(repo), *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({result.returncode}): {result.stdout}{result.stderr}")


def make_repository(root, tree, tag=None):
    """A git repository that holds a copy of a fixture tree in one commit, tagged when asked."""
    repo = Path(tempfile.mkdtemp(dir=root))
    shutil.copytree(FIXTURES / tree, repo, dirs_exist_ok=True)
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "baseline")
    if tag:
        git(repo, "tag", tag)
    return repo


def replace_tree(repo, tree):
    shutil.rmtree(repo / "src")
    shutil.copytree(FIXTURES / tree, repo, dirs_exist_ok=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")


class OptionsTest(unittest.TestCase):
    def test_defaults_are_off(self):
        self.assertEqual(bc.parse_options("false", "", "auto"), bc.Options(False, "", "auto"))

    def test_enabled_with_an_explicit_baseline_and_mode(self):
        self.assertEqual(bc.parse_options("true", "v2.0.0-rc.6", "block"), bc.Options(True, "v2.0.0-rc.6", "block"))

    def test_rejects_bad_values(self):
        cases = [
            ("yes", "", "auto"), ("true", "", "strict"), ("true", "-v1", "auto"), ("true", "a..b", "auto"),
            ("true", "v1 0", "auto"), ("true", "v1;rm", "auto"), ("true", "x" * 200, "auto"),
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(bc.BcError):
                bc.parse_options(*case)

    def test_dev_dependencies_default_on_and_can_be_turned_off(self):
        self.assertTrue(bc.parse_options("true", "", "auto").dev_dependencies)
        self.assertFalse(bc.parse_options("true", "", "auto", "false").dev_dependencies)
        with self.assertRaises(bc.BcError):
            bc.parse_options("true", "", "auto", "yes")

    def test_baseline_and_mode_need_the_check(self):
        for case in (("false", "v1.0.0", "auto"), ("false", "", "report"), ("false", "", "auto", "false")):
            with self.subTest(case=case), self.assertRaises(bc.BcError):
                bc.parse_options(*case)


class ExtraClassmapTest(unittest.TestCase):
    STUBS = "acme/host-stubs"

    def test_lines_are_parsed_and_merged_by_package(self):
        value = "acme/host-stubs:stubs/lib\n\n  acme/host-stubs:stubs/message/  \nacme/other:src\nacme/host-stubs:stubs/lib\n"
        self.assertEqual(
            bc.parse_extra_classmap(value),
            (("acme/host-stubs", ("stubs/lib", "stubs/message")), ("acme/other", ("src",))),
        )
        self.assertEqual(bc.parse_options("true", "", "auto", "true", "acme/host-stubs:stubs").extra_classmap, (("acme/host-stubs", ("stubs",)),))

    def test_rejects_bad_lines(self):
        for line in (
            "acme/host-stubs", "acme/host-stubs:", "acme/host-stubs:/stubs", "acme/host-stubs:../stubs",
            "acme/host-stubs:stubs/../../x", "acme/host-stubs:./stubs", "Acme/Stubs:stubs", "acme:stubs",
            "acme/host-stubs:stubs dir", "--option:stubs", "acme/host-stubs:-stubs",
        ):
            with self.subTest(line=line), self.assertRaises(bc.BcError):
                bc.parse_extra_classmap(line)

    def test_needs_the_check_and_the_dev_dependencies(self):
        with self.assertRaises(bc.BcError):
            bc.parse_options("false", "", "auto", "true", "acme/host-stubs:stubs")
        with self.assertRaises(bc.BcError):
            bc.parse_options("true", "", "auto", "false", "acme/host-stubs:stubs")

    def vendor(self, root):
        vendor = Path(root) / "vendor"
        package = vendor / self.STUBS
        (package / "stubs" / "lib" / "task").mkdir(parents=True)
        (package / "stubs" / "lib" / "task" / "adhoc_task.stub.php").write_text("<?php namespace core\\task; abstract class adhoc_task {}\n")
        (package / "stubs" / "message").mkdir(parents=True)
        (package / "stubs" / "message" / "api.stub.php").write_text("<?php namespace core_message; class api {}\n")
        (package / "stubs" / "other.stub.php").write_text("<?php class other {}\n")
        (package / "composer.json").write_text('{"name": "acme/host-stubs", "autoload": {"files": []}}')
        (vendor / "composer").mkdir()
        (vendor / "composer" / "installed.json").write_text(
            '{"packages": [{"name": "acme/host-stubs", "version": "v5.3.2", "license": ["GPL-3.0-or-later"]}]}'
        )
        return vendor

    def test_the_package_copy_holds_the_paths_and_a_classmap_over_them(self):
        with tempfile.TemporaryDirectory() as root:
            vendor = self.vendor(root)
            base = Path(root) / "work" / "packages"
            [target] = bc.build_classmap_packages(vendor, ((self.STUBS, ("stubs/lib", "stubs/message")),), base)

            self.assertEqual(target, base / self.STUBS)
            manifest = __import__("json").loads((target / "composer.json").read_text())
            self.assertEqual(manifest, {
                "name": "acme/host-stubs", "version": "v5.3.2", "type": "library",
                "autoload": {"classmap": ["stubs/lib", "stubs/message"]}, "license": ["GPL-3.0-or-later"],
            })
            self.assertTrue((target / "stubs" / "lib" / "task" / "adhoc_task.stub.php").is_file())
            self.assertTrue((target / "stubs" / "message" / "api.stub.php").is_file())
            self.assertFalse((target / "stubs" / "other.stub.php").exists(), "only the named paths are copied")

    def test_a_package_that_is_not_installed_or_a_missing_path_stops_the_check(self):
        with tempfile.TemporaryDirectory() as root:
            vendor = self.vendor(root)
            base = Path(root) / "work"
            with self.assertRaisesRegex(bc.BcError, "not installed"):
                bc.build_classmap_packages(vendor, (("acme/absent", ("stubs",)),), base)
            with self.assertRaisesRegex(bc.BcError, "does not exist"):
                bc.build_classmap_packages(vendor, ((self.STUBS, ("stubs/none",)),), base)

    def test_a_link_that_leaves_the_package_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            vendor = self.vendor(root)
            outside = Path(root) / "outside"
            outside.mkdir()
            (vendor / self.STUBS / "stubs" / "escape").symlink_to(outside)
            with self.assertRaisesRegex(bc.BcError, "leaves the package"):
                bc.build_classmap_packages(vendor, ((self.STUBS, ("stubs/escape",)),), Path(root) / "work")

    def composer_config(self, home, cache="/cache"):
        """A fake `composer config --global <key>` that answers home and cache-dir."""
        def run(command, **kwargs):
            answer = {"home": str(home), "cache-dir": cache}.get(command[-1], "")
            return subprocess.CompletedProcess(command, 0, answer + "\n", "")
        return run

    def test_the_composer_home_adds_a_path_repository_and_links_the_auth(self):
        with tempfile.TemporaryDirectory() as root:
            # Composer reports its home itself: an XDG home, not COMPOSER_HOME.
            original = Path(root) / "config" / "composer"
            original.mkdir(parents=True)
            (original / "auth.json").write_text("{}")
            (original / "config.json").write_text('{"repositories": [{"type": "composer", "url": "https://repo.example"}]}')
            package = Path(root) / "packages" / self.STUBS
            with mock.patch.dict(os.environ, {}, clear=False), \
                    mock.patch.object(bc.subprocess, "run", side_effect=self.composer_config(original)):
                os.environ.pop("COMPOSER_HOME", None)
                env = bc.classmap_environment(Path(root) / "work", [package])

            home = Path(env["COMPOSER_HOME"])
            self.assertEqual(home, Path(root) / "work" / "classmap-home")
            self.assertEqual(env["COMPOSER_CACHE_DIR"], "/cache")
            config = __import__("json").loads((home / "config.json").read_text())
            self.assertEqual(config, {"repositories": [
                {"type": "path", "url": str(package), "canonical": False, "options": {"symlink": False}},
                {"type": "composer", "url": "https://repo.example"},
            ]}, "the copy first and not canonical, the runner's repositories kept")
            self.assertTrue((home / "auth.json").is_symlink(), "linked, not copied")
            self.assertEqual((home / "auth.json").resolve(), (original / "auth.json").resolve())

    def test_a_dangling_auth_link_is_replaced_and_no_auth_leaves_none(self):
        with tempfile.TemporaryDirectory() as root:
            original = Path(root) / "home"
            original.mkdir()
            work = Path(root) / "work"
            (work / "classmap-home").mkdir(parents=True)
            (work / "classmap-home" / "auth.json").symlink_to(Path(root) / "gone.json")
            with mock.patch.object(bc.subprocess, "run", side_effect=self.composer_config(original)):
                env = bc.classmap_environment(work, [])
            self.assertFalse((Path(env["COMPOSER_HOME"]) / "auth.json").is_symlink(), "no global auth.json, no link")

    def test_a_link_inside_a_named_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as root:
            vendor = self.vendor(root)
            outside = Path(root) / "secret.txt"
            outside.write_text("x")
            (vendor / self.STUBS / "stubs" / "lib" / "task" / "leak.stub.php").symlink_to(outside)
            with self.assertRaisesRegex(bc.BcError, "holds a link"):
                bc.build_classmap_packages(vendor, ((self.STUBS, ("stubs/lib",)),), Path(root) / "work")

    def test_the_package_name_is_matched_in_linear_time(self):
        hostile = "a" * 40 + "!" + "/b"
        started = time.monotonic()
        with self.assertRaises(bc.BcError):
            bc.parse_extra_classmap(hostile + ":stubs")
        self.assertIsNone(bc.PACKAGE_RE.fullmatch("a-" * 5000 + "/x" + "_" * 3))
        self.assertLess(time.monotonic() - started, 1.0)


class BaselineTest(unittest.TestCase):
    def test_semver_precedence(self):
        order = ["v1.0.0-alpha", "v1.0.0-alpha.1", "v1.0.0-alpha.beta", "v1.0.0-beta", "v1.0.0-beta.2",
                 "v1.0.0-beta.11", "v1.0.0-rc.1", "v1.0.0", "v1.0.1", "v1.10.0", "v2.0.0-rc.6", "v2.0.0"]
        keys = [bc.parse_semver(tag) for tag in order]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(keys)), len(keys))

    def test_ignores_tags_that_are_not_semver(self):
        self.assertIsNone(bc.parse_semver("release-2"))
        self.assertIsNone(bc.parse_semver("v1.0"))
        self.assertIsNone(bc.parse_semver("v01.0.0"))

    def test_latest_prerelease_when_no_stable_tag(self):
        self.assertEqual(bc.pick_baseline(["v2.0.0-rc.2", "v2.0.0-rc.10", "v2.0.0-rc.9", "v1", "x"]), "v2.0.0-rc.10")

    def test_numeric_prerelease_identifiers_compare_as_numbers(self):
        self.assertEqual(bc.pick_baseline(["v2.0.0-rc.6", "v2.0.0-rc.7"]), "v2.0.0-rc.7")

    def test_highest_tag_by_precedence_not_the_highest_stable_tag(self):
        tags = ["v1.14.0", "v1.15.0", "v2.0.0-rc.5", "v2.0.0-rc.6"]
        self.assertEqual(bc.pick_baseline(tags), "v2.0.0-rc.6")
        self.assertEqual(bc.derive_mode(bc.pick_baseline(tags), "auto"), "report")

    def test_a_release_outranks_its_release_candidates(self):
        tags = ["v2.0.0-rc.6", "v2.0.0"]
        self.assertEqual(bc.pick_baseline(tags), "v2.0.0")
        self.assertEqual(bc.derive_mode(bc.pick_baseline(tags), "auto"), "block")

    def test_after_a_release_a_later_release_candidate_keeps_the_release_as_baseline(self):
        tags = ["v2.0.0", "v2.1.0-rc.1"]
        self.assertEqual(bc.pick_baseline(tags), "v2.0.0")
        self.assertEqual(bc.derive_mode(bc.pick_baseline(tags), "auto"), "block")

    def test_a_new_major_in_development_compares_with_its_pre_release(self):
        tags = ["v2.3.0", "v3.0.0-rc.1"]
        self.assertEqual(bc.pick_baseline(tags), "v3.0.0-rc.1")
        self.assertEqual(bc.derive_mode(bc.pick_baseline(tags), "auto"), "report")

    def test_latest_patch_of_the_highest_release(self):
        tags = ["v2.0.0-rc.6", "v2.0.0", "v2.0.1", "v1.15.0"]
        self.assertEqual(bc.pick_baseline(tags), "v2.0.1")

    def test_no_tag_is_an_error_that_names_the_fetch_depth(self):
        with self.assertRaisesRegex(bc.BcError, "fetch-depth: 0"):
            bc.pick_baseline(["not-a-version"])

    def test_resolves_from_the_git_tags_without_a_fixed_version(self):
        with tempfile.TemporaryDirectory() as root:
            repo = make_repository(root, "baseline", "v3.1.0-rc.4")
            git(repo, "tag", "v3.1.0-rc.5")
            self.assertEqual(bc.resolve_baseline(repo, ""), "v3.1.0-rc.5")
            git(repo, "tag", "v3.1.0")
            self.assertEqual(bc.resolve_baseline(repo, ""), "v3.1.0")

    def test_explicit_baseline_must_exist(self):
        with tempfile.TemporaryDirectory() as root:
            repo = make_repository(root, "baseline", "v1.0.0-rc.1")
            self.assertEqual(bc.resolve_baseline(repo, "v1.0.0-rc.1"), "v1.0.0-rc.1")
            with self.assertRaisesRegex(bc.BcError, "not a tag or ref"):
                bc.resolve_baseline(repo, "v9.9.9")


class ModeTest(unittest.TestCase):
    def test_prerelease_reports_and_stable_blocks(self):
        self.assertEqual(bc.derive_mode("v2.0.0-rc.6", "auto"), "report")
        self.assertEqual(bc.derive_mode("v2.0.0", "auto"), "block")
        self.assertEqual(bc.derive_mode("2.3.1", "auto"), "block")

    def test_explicit_mode_wins(self):
        self.assertEqual(bc.derive_mode("v2.0.0-rc.6", "block"), "block")
        self.assertEqual(bc.derive_mode("v2.0.0", "report"), "report")

    def test_auto_needs_a_release_tag(self):
        with self.assertRaisesRegex(bc.BcError, "bc-mode"):
            bc.derive_mode("main", "auto")


class ApiSymbolsTest(unittest.TestCase):
    def tagged(self, source):
        return bc.api_symbols({"src/X.php": source})

    def test_reads_the_fixture_baseline(self):
        sources = {
            str(path.relative_to(FIXTURES / "baseline")): path.read_text(encoding="utf-8")
            for path in (FIXTURES / "baseline").rglob("*.php")
        }
        self.assertEqual(bc.api_symbols(sources), API)

    def test_docblock_forms(self):
        cases = {
            "single line": "<?php\nnamespace A;\n/** @api */\nclass X {}\n",
            "same line": "<?php\nnamespace A;\n/** @api */ class X {}\n",
            "multi line": "<?php\nnamespace A;\n/**\n * Text.\n *\n * @api\n */\nfinal class X {}\n",
            "interface": "<?php\nnamespace A;\n/** @api */\ninterface X {}\n",
            "trait": "<?php\nnamespace A;\n/** @api */\ntrait X {}\n",
            "enum": "<?php\nnamespace A;\n/** @api */\nenum X {}\n",
            "abstract": "<?php\nnamespace A;\n/** @api */\nabstract class X {}\n",
            "attribute between": "<?php\nnamespace A;\n/** @api */\n#[Attr]\nfinal readonly class X {}\n",
        }
        for name, source in cases.items():
            with self.subTest(name):
                self.assertEqual(self.tagged(source), {"A\\X"})

    def test_attribute_forms(self):
        cases = {
            "array argument": "<?php\nnamespace A;\n/** @api */\n#[Attr(['a', 'b'])]\nclass X {}\n",
            "several on one line": "<?php\nnamespace A;\n/** @api */\n#[A]#[B(1)] #[C]\nclass X {}\n",
            "inline before the class": "<?php\nnamespace A;\n/** @api */ #[A(['x'])] final class X {}\n",
            "several lines": "<?php\nnamespace A;\n/** @api */\n#[A]\n#[B]\n\nclass X {}\n",
        }
        for name, source in cases.items():
            with self.subTest(name):
                self.assertEqual(self.tagged(source), {"A\\X"})

    def test_hostile_input_is_scanned_in_linear_time(self):
        cases = {
            "unclosed attribute": "<?php\n#[" + "a" * 50000 + "\nclass X {}\n",
            "unclosed on the last line": "<?php\n#[" + "a" * 50000,
            "many attributes without a class": "#[A] " * 20000 + "\n",
            "closings in a row": "#[" + "]#[" * 20000 + "\n",
            "nested openings": "#[" + "[" * 50000 + "\n",
            "blanks": "<?php\n" + " " * 50000 + "#[A]" + " " * 50000 + "\n",
            "attribute lines": "#[A]\n" * 20000,
        }
        for name, source in cases.items():
            with self.subTest(name):
                started = time.monotonic()
                bc.api_symbols({"src/X.php": source})
                self.assertLess(time.monotonic() - started, 1.0)

    def test_blank_attributes_keeps_the_offsets(self):
        text = "a #[X(['y'])] b\n#[open\n"
        blanked = bc.blank_attributes(text)
        self.assertEqual(len(blanked), len(text))
        self.assertEqual(blanked, "a " + " " * 11 + " b\n#[open\n")

    def test_untagged_internal_and_look_alikes_are_not_api(self):
        cases = {
            "internal": "<?php\nnamespace A;\n/** @internal */\nclass X {}\n",
            "no docblock": "<?php\nnamespace A;\nclass X {}\n",
            "other tag": "<?php\nnamespace A;\n/** @api-extra */\nclass X {}\n",
            "tag in prose": "<?php\nnamespace A;\n/** Uses the @api of Y. */\nclass X {}\n",
            "docblock of another symbol": "<?php\nnamespace A;\n/** @api */\nfunction f() {}\nclass X {}\n",
            "anonymous class": "<?php\nnamespace A;\n/** @api */\n$x = new class extends Y {};\n",
        }
        for name, source in cases.items():
            with self.subTest(name):
                self.assertEqual(self.tagged(source), set())

    def test_global_namespace_and_two_classes(self):
        source = "<?php\n/** @api */\nclass One {}\nclass Two {}\n"
        self.assertEqual(self.tagged(source), {"One"})

    def test_vendor_files_are_not_read(self):
        with tempfile.TemporaryDirectory() as root:
            repo = make_repository(root, "baseline")
            (repo / "vendor" / "x").mkdir(parents=True)
            (repo / "vendor" / "x" / "Dep.php").write_text("<?php\n/** @api */\nclass Dep {}\n")
            git(repo, "add", "-f", "-A")
            git(repo, "commit", "-q", "-m", "vendor")
            self.assertNotIn("vendor/x/Dep.php", bc.baseline_php_sources(repo, "HEAD"))
            self.assertIn("src/Greeter.php", bc.baseline_php_sources(repo, "HEAD"))


class OwnerTest(unittest.TestCase):
    def test_roave_line_shapes(self):
        cases = {
            "- [BC] Method Fixture\\Bc\\Greeter#shout() was removed": "Fixture\\Bc\\Greeter",
            "- [BC] The number of required arguments for A\\B#c() increased from 0 to 1": "A\\B",
            "- [BC] Parameter x was added to Method a() of class A\\Plain": "A\\Plain",
            "- [BC] Class A\\Gone was removed": "A\\Gone",
            "- [BC] Interface A\\I was removed": "A\\I",
            "- [BC] Constant A\\B::C was removed": "A\\B",
            "- [BC] Property A\\B#$p changed type from \\A\\X to \\A\\Y": "A\\B",
            "- [BC] Method Top#m() was removed": "Top",
        }
        for line, owner in cases.items():
            with self.subTest(line=line):
                self.assertEqual(bc.owner_class(line), owner)

    def test_unknown_shape(self):
        self.assertIsNone(bc.owner_class("- [BC] Something happened"))


class FilterTest(unittest.TestCase):
    def test_removed_api_method_gives_a_break_line(self):
        filtered = bc.filter_roave_output(API_BREAK_OUTPUT, API)
        self.assertEqual(filtered.kept, 1)
        self.assertEqual(filtered.sections, {"Removed": ["- [BC] Method Fixture\\Bc\\Greeter#shout() was removed"]})

    def test_change_of_an_untagged_class_gives_no_line(self):
        filtered = bc.filter_roave_output(INTERNAL_CHANGE_OUTPUT, API)
        self.assertEqual((filtered.kept, filtered.dropped, filtered.sections), (0, 1, {}))

    def test_skipped_section_and_log_noise_are_ignored(self):
        output = (
            "## banner\n - [BC] Method A\\Api#x() was removed\n# Added\n\n# Changed\n"
            " - [BC] Parameter y was added to Method m() of class A\\Api\n# Skipped\n - [BC] Method A\\Api#z() was removed\n"
        )
        filtered = bc.filter_roave_output(output, {"A\\Api"})
        self.assertEqual(filtered.sections, {"Changed": ["- [BC] Parameter y was added to Method m() of class A\\Api"]})

    def test_a_line_without_a_class_is_kept_and_marked(self):
        filtered = bc.filter_roave_output("# Changed\n - [BC] Something odd\n", set())
        self.assertEqual(filtered.sections, {"Changed": ["- [BC] Something odd (class not identified)"]})

    def test_report_text(self):
        filtered = bc.filter_roave_output(API_BREAK_OUTPUT, API)
        report = bc.render_report("v2.0.0-rc.6", "report", filtered)
        self.assertIn("Baseline: `v2.0.0-rc.6`. Mode: report", report)
        self.assertIn("@api breaks: 1.", report)
        self.assertIn("### Removed\n\n- [BC] Method Fixture\\Bc\\Greeter#shout() was removed", report)
        clean = bc.render_report("v2.0.0", "block", bc.filter_roave_output(INTERNAL_CHANGE_OUTPUT, API))
        self.assertIn("No break of an @api symbol.", clean)
        self.assertIn("1 break(s) of symbols that are not tagged @api were left out.", clean)


class PlanTest(unittest.TestCase):
    def plan(self, **values):
        args = {"bc_check": "true", "bc_baseline": "", "bc_mode": "auto", "bc_dev_dependencies": "true", "dry_run": "true"}
        args.update(values)
        out = io.StringIO()
        with redirect_stdout(out):
            status = bc.command_plan(argparse.Namespace(**args))
        return status, out.getvalue()

    def test_off(self):
        self.assertEqual(self.plan(bc_check="false"), (0, "BC check: off.\n"))

    def test_prints_the_plan_without_resolving_tags(self):
        status, text = self.plan()
        self.assertEqual(status, 0)
        self.assertIn("Would run the @api BC check", text)
        self.assertIn("latest published tag", text)
        self.assertIn(bc.ROAVE_CONSTRAINT, text)

    def test_the_plan_says_whether_the_dev_dependencies_are_installed(self):
        self.assertIn("with the require-dev dependencies", self.plan()[1])
        self.assertIn("without the require-dev dependencies", self.plan(bc_dev_dependencies="false")[1])

    def test_explicit_baseline_derives_the_mode(self):
        self.assertIn("mode report;", self.plan(bc_baseline="v2.0.0-rc.6")[1])
        self.assertIn("mode block;", self.plan(bc_baseline="v2.0.0")[1])


def run_args(repo, work, **overrides):
    values = {
        "bc_check": "true", "bc_baseline": "", "bc_mode": "auto", "bc_dev_dependencies": "true",
        "repo": str(repo), "work_dir": str(work),
        "summary_file": str(Path(work) / "summary.md"), "github_output": str(Path(work) / "output.txt"),
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def read_outputs(path):
    return dict(line.split("=", 1) for line in Path(path).read_text(encoding="utf-8").splitlines())


class RoaveCommandTest(unittest.TestCase):
    """The roave command line: require-dev is installed unless turned off."""

    def command(self, dev):
        completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with mock.patch.object(bc.subprocess, "run", return_value=completed) as run, redirect_stdout(io.StringIO()):
            bc.run_roave(Path("/roave"), Path("/repo"), "v1.0.0", dev)
        return run.call_args.args[0]

    def test_installs_the_dev_dependencies_by_default(self):
        self.assertIn("--install-development-dependencies", self.command(True))

    def test_leaves_them_out_when_turned_off(self):
        self.assertNotIn("--install-development-dependencies", self.command(False))


class InstallRoaveTest(unittest.TestCase):
    """The temporary roave project: no plugins, and only the listed advisories ignored."""

    def test_the_project_ignores_only_the_listed_advisories(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        completed = subprocess.CompletedProcess([], 1)
        with mock.patch.object(bc.subprocess, "run", return_value=completed), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(bc.BcError, "failed with exit code 1"):
                bc.install_roave(Path(root))
        config = json.loads((Path(root) / "roave" / "composer.json").read_text(encoding="utf-8"))["config"]

        self.assertIs(config["allow-plugins"], False)
        self.assertEqual(sorted(config["audit"]["ignore"]), ["PKSA-m8t6-hj2n-hhkz"])
        self.assertNotIn("block-insecure", config["audit"])


class RunTest(unittest.TestCase):
    """command_run with a fake roave: modes, outputs and tool failures."""

    def run_with(self, tag, status, output, **overrides):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        repo = make_repository(root, "baseline", tag)
        work = Path(root) / "work"
        args = run_args(repo, work, **overrides)
        with mock.patch.object(bc, "install_roave", return_value=Path(root)), \
                mock.patch.object(bc, "run_roave", return_value=(status, output)) as roave, \
                redirect_stdout(io.StringIO()) as out:
            code = bc.command_run(args)
        return code, work, out.getvalue(), roave

    def test_an_extra_classmap_runs_roave_with_its_composer_home(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        repo = make_repository(root, "baseline", "v2.0.0-rc.6")
        work = Path(root) / "work"
        args = run_args(repo, work, bc_extra_classmap="acme/host-stubs:stubs/lib")
        package = work / "classmap-packages" / "acme/host-stubs"
        environment = {"COMPOSER_HOME": str(work / "classmap-home")}
        with mock.patch.object(bc, "build_classmap_packages", return_value=[package]) as build, \
                mock.patch.object(bc, "classmap_environment", return_value=environment) as home, \
                mock.patch.object(bc, "install_roave", return_value=Path(root)), \
                mock.patch.object(bc, "run_roave", return_value=(0, "")) as roave, \
                redirect_stdout(io.StringIO()):
            code = bc.command_run(args)

        self.assertEqual(code, 0)
        build.assert_called_once_with(Path(repo).resolve() / "vendor", (("acme/host-stubs", ("stubs/lib",)),), work.resolve() / "classmap-packages")
        home.assert_called_once_with(work.resolve(), [package])
        self.assertEqual(roave.call_args.kwargs["env"], environment)

    def test_without_an_extra_classmap_roave_keeps_the_environment(self):
        code, work, out, roave = self.run_with("v2.0.0-rc.6", 0, "")
        self.assertEqual(code, 0)
        self.assertNotIn("env", roave.call_args.kwargs)

    def test_report_mode_does_not_fail_on_a_break(self):
        code, work, out, roave = self.run_with("v2.0.0-rc.6", 3, API_BREAK_OUTPUT)
        self.assertEqual(code, 0)
        self.assertIn("::warning::1 @api break(s)", out)
        self.assertEqual(roave.call_args.args[2], "v2.0.0-rc.6")
        self.assertEqual(read_outputs(work / "output.txt"), {
            "bc-report": str(work.resolve() / "bc-report.md"), "bc-baseline": "v2.0.0-rc.6", "bc-mode": "report", "bc-breaks": "1", "bc-result": "break",
        })
        self.assertIn("Method Fixture\\Bc\\Greeter#shout() was removed", (work / "summary.md").read_text())
        self.assertEqual((work / "summary.md").read_text(), (work / "bc-report.md").read_text() + "\n")

    def test_block_mode_fails_on_a_break(self):
        code, work, out, _ = self.run_with("v2.0.0", 3, API_BREAK_OUTPUT)
        self.assertEqual(code, 1)
        self.assertIn("::error title=BC check: break::1 @api break(s) against v2.0.0", out)
        outputs = read_outputs(work / "output.txt")
        self.assertEqual(outputs["bc-mode"], "block")
        self.assertEqual(outputs["bc-result"], "break")

    def test_block_mode_passes_without_an_api_break(self):
        code, work, _, _ = self.run_with("v2.0.0", 3, INTERNAL_CHANGE_OUTPUT)
        self.assertEqual(code, 0)
        outputs = read_outputs(work / "output.txt")
        self.assertEqual(outputs["bc-breaks"], "0")
        self.assertEqual(outputs["bc-result"], "pass")

    def test_explicit_mode_overrides_the_baseline(self):
        code, _, _, _ = self.run_with("v2.0.0", 3, API_BREAK_OUTPUT, bc_mode="report")
        self.assertEqual(code, 0)
        code, _, _, _ = self.run_with("v2.0.0-rc.6", 3, API_BREAK_OUTPUT, bc_mode="block")
        self.assertEqual(code, 1)

    def test_a_tool_failure_fails_the_job_even_in_report_mode(self):
        code, work, out, _ = self.run_with("v2.0.0-rc.6", 1, "")
        self.assertEqual(code, 1)
        self.assertIn("::error title=BC check: tool error, not a break::The BC check could not run: roave/backward-compatibility-check failed with exit code 1", out)
        self.assertIn("could not run", (work / "summary.md").read_text())
        self.assertIn("tool error, not a break", (work / "summary.md").read_text())
        outputs = read_outputs(work / "output.txt")
        self.assertNotIn("bc-breaks", outputs)
        self.assertEqual(outputs["bc-result"], "error")

    def test_a_tool_failure_still_publishes_the_mode_it_resolved(self):
        """A caller gates on bc-mode, so a failure after the mode resolved must still say it."""
        for tag, mode in (("v2.0.0-rc.6", "report"), ("v2.0.0", "block")):
            with self.subTest(tag=tag):
                code, work, _, _ = self.run_with(tag, 1, "")
                self.assertEqual(code, 1)
                outputs = read_outputs(work / "output.txt")
                self.assertEqual(outputs["bc-mode"], mode)
                self.assertEqual(outputs["bc-baseline"], tag)

    def test_a_failure_before_the_mode_resolves_publishes_unknown(self):
        """Without a tag the mode never resolves; unknown keeps a caller's gate closed."""
        code, work, _, _ = self.run_with(None, 0, "")
        self.assertEqual(code, 1)
        outputs = read_outputs(work / "output.txt")
        self.assertEqual(outputs["bc-mode"], "unknown")
        self.assertEqual(outputs["bc-result"], "error")
        self.assertNotIn("bc-baseline", outputs)

    def test_a_missing_tag_fails_the_job_in_every_mode(self):
        for mode in ("auto", "report"):
            with self.subTest(mode=mode):
                code, _, out, roave = self.run_with(None, 0, "", bc_mode=mode)
                self.assertEqual(code, 1)
                self.assertIn("fetch-depth: 0", out)
                roave.assert_not_called()

    def test_off_does_nothing(self):
        code, work, _, roave = self.run_with("v1.0.0", 0, "", bc_check="false")
        self.assertEqual(code, 0)
        roave.assert_not_called()
        self.assertFalse((work / "output.txt").exists())

    def test_the_library_must_be_the_git_top_level(self):
        with tempfile.TemporaryDirectory() as root:
            repo = make_repository(root, "baseline", "v1.0.0")
            with self.assertRaisesRegex(bc.BcError, "git top level"):
                bc.check_repository(repo / "src")


@unittest.skipUnless(
    shutil.which("php") and shutil.which("composer"),
    "php and composer are required for the end-to-end BC check with roave; install them to run it",
)
class EndToEndTest(unittest.TestCase):
    """Runs the real roave on the fixtures: install, compare, filter."""

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        cls.project = bc.install_roave(Path(cls.root))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def run_case(self, change, tag="v2.0.0-rc.1", **overrides):
        repo = make_repository(self.root, "baseline", tag)
        replace_tree(repo, change)
        work = Path(tempfile.mkdtemp(dir=self.root))
        args = run_args(repo, work, **overrides)
        with mock.patch.object(bc, "install_roave", return_value=self.project), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            code = bc.command_run(args)
        return code, work, out.getvalue()

    def run_stubs_case(self, classmap):
        """A library whose @api class extends a class of a stubs package without
        autoload rules, served by a repository of the global Composer config."""
        home = Path(tempfile.mkdtemp(dir=self.root))
        (home / "config.json").write_text(__import__("json").dumps({"repositories": [
            {"type": "path", "url": str(FIXTURES / "stubs-package"), "options": {"symlink": False}},
        ]}))
        repo = make_repository(self.root, "stubs-baseline", "v2.0.0-rc.1")
        with mock.patch.dict(os.environ, {"COMPOSER_HOME": str(home)}):
            subprocess.run(
                ["composer", "install", "--no-interaction", "--no-progress", "--working-dir", str(repo)],
                check=True, capture_output=True,
            )
            replace_tree(repo, "stubs-api-break")
            work = Path(tempfile.mkdtemp(dir=self.root))
            args = run_args(repo, work, bc_extra_classmap=classmap)
            with mock.patch.object(bc, "install_roave", return_value=self.project), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = bc.command_run(args)
        return code, work, out.getvalue()

    def test_a_class_that_extends_a_stub_is_skipped_without_the_classmap(self):
        code, work, out = self.run_stubs_case("")
        self.assertEqual(code, 0, out)
        self.assertIn('Class "Host\\Task" could not be found in the located source', out)
        self.assertEqual(read_outputs(work / "output.txt")["bc-breaks"], "0", "the removed method is not seen")

    def test_a_base_that_does_not_accept_the_copied_version_installs_the_original(self):
        """The head installs stubs 2.0.0, the base requires 1.0.0: with the copy not
        canonical the base installs 1.0.0 from the runner's repositories, and the
        check runs (the base side lists the class as Skipped) instead of failing."""
        home = Path(tempfile.mkdtemp(dir=self.root))
        (home / "config.json").write_text(__import__("json").dumps({"repositories": [
            # Two versions of one package, as a registry serves them.
            {"type": "path", "url": str(FIXTURES / "stubs-package"), "canonical": False, "options": {"symlink": False}},
            {"type": "path", "url": str(FIXTURES / "stubs-package-2"), "canonical": False, "options": {"symlink": False}},
        ]}))
        repo = make_repository(self.root, "stubs-baseline", "v2.0.0-rc.1")
        with mock.patch.dict(os.environ, {"COMPOSER_HOME": str(home)}):
            replace_tree(repo, "stubs-next-major")
            subprocess.run(
                ["composer", "install", "--no-interaction", "--no-progress", "--working-dir", str(repo)],
                check=True, capture_output=True,
            )
            work = Path(tempfile.mkdtemp(dir=self.root))
            args = run_args(repo, work, bc_extra_classmap="fixture/host-stubs:stubs")
            with mock.patch.object(bc, "install_roave", return_value=self.project), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                code = bc.command_run(args)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Installing fixture/host-stubs (1.0.0)", out.getvalue())
        self.assertIn("Installing fixture/host-stubs (2.0.0)", out.getvalue())

    def test_with_the_classmap_a_class_that_extends_a_stub_is_compared(self):
        code, work, out = self.run_stubs_case("fixture/host-stubs:stubs")
        self.assertEqual(code, 0, out)
        self.assertNotIn("could not be found in the located source", out)
        self.assertEqual(read_outputs(work / "output.txt")["bc-breaks"], "1")
        self.assertIn("- [BC] Method Fixture\\Stubs\\Job#label() was removed", (work / "bc-report.md").read_text())

    def test_removed_api_method_is_in_the_report(self):
        code, work, out = self.run_case("api-break")
        self.assertEqual(code, 0, out)
        self.assertEqual(read_outputs(work / "output.txt")["bc-breaks"], "1")
        self.assertIn("- [BC] Method Fixture\\Bc\\Greeter#shout() was removed", (work / "bc-report.md").read_text())

    def test_removed_api_method_blocks_against_a_stable_baseline(self):
        code, work, out = self.run_case("api-break", tag="v2.0.0")
        self.assertEqual(code, 1, out)
        self.assertEqual(read_outputs(work / "output.txt")["bc-mode"], "block")

    def test_change_of_internal_and_untagged_classes_gives_no_line(self):
        code, work, out = self.run_case("internal-change", tag="v2.0.0")
        self.assertEqual(code, 0, out)
        self.assertEqual(read_outputs(work / "output.txt")["bc-breaks"], "0")
        report = (work / "bc-report.md").read_text()
        self.assertNotIn("[BC]", report)
        self.assertNotIn("Engine", report)
        self.assertNotIn("Helper#help", report)


class WorkflowCommandTest(unittest.TestCase):
    def test_tool_text_is_printed_with_the_workflow_commands_stopped(self):
        texts = []
        for _ in range(2):
            out = io.StringIO()
            with redirect_stdout(out):
                bc.print_untrusted("line\n::error::injected\n::endgroup::")
            texts.append(out.getvalue())
        tokens = []
        for text in texts:
            lines = text.splitlines()
            match = re.fullmatch(r"::stop-commands::([0-9a-f]{32})", lines[0])
            self.assertIsNotNone(match, text)
            self.assertEqual(lines[1:4], ["line", "::error::injected", "::endgroup::"])
            self.assertEqual(lines[4], f"::{match.group(1)}::")
            tokens.append(match.group(1))
        self.assertNotEqual(tokens[0], tokens[1])

    def test_a_message_stays_one_command(self):
        self.assertEqual(bc.escape_data("a\r\n::error::b 100%"), "a%0D%0A::error::b 100%25")


if __name__ == "__main__":
    unittest.main()
