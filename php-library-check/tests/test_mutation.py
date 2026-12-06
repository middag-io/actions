"""Tests of scripts/mutation.py: inputs, the configuration, the gates and the run.

Infection is never run here: the run tests replace the download and the
Infection process, and read a JSON log recorded from Infection on the red
fixture fixtures/mutation-survivor (fixtures/recorded). The real run on that
fixture is the dry-run-php-library-check-red-mutation job of the CI.
The second recorded log comes from the same fixture with one more file
without a test (src/Extra.php, "return $value * 2 + 1;"), so it also holds
uncovered mutants.

Run: python3 -I -B -m unittest discover -s tests -v (from the component folder).
"""

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import mutation  # noqa: E402

FIXTURES = HERE / "fixtures"
RECORDED_LOG = (FIXTURES / "recorded" / "infection-mutation-survivor.json").read_text(encoding="utf-8")
UNCOVERED_LOG = (FIXTURES / "recorded" / "infection-mutation-survivor-uncovered.json").read_text(encoding="utf-8")
ONLY_UNCOVERED_LOG = json.dumps({**{key: [] for key in (*mutation.DETECTED_KINDS, mutation.ESCAPED_KIND)},
                                 "uncovered": json.loads(UNCOVERED_LOG)["uncovered"]})
PHAR = b"fake infection phar"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_of(data):
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return FakeResponse(data)

    opener.calls = calls
    return opener


def run_args(work, library, **values):
    defaults = {
        "mutation": "true", "min_covered_msi": "80", "paths": "", "git_diff_base": "origin/main",
        "library_dir": str(library), "work_dir": str(work / "work"), "artifact_name": "php-library-check-mutation",
        "summary_file": str(work / "summary.md"), "github_output": str(work / "output"),
    }
    defaults.update(values)
    return argparse.Namespace(**defaults)


def git(cwd, *command):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                    *command], cwd=cwd, check=True, capture_output=True)


def git_library(library, changes):
    """Commits library as the branch base, then commits changes (path: text or None to delete) on top of it."""
    git(library, "init", "-q")
    git(library, "add", "-A")
    git(library, "commit", "-q", "-m", "base")
    git(library, "branch", "base")
    for name, text in changes.items():
        path = library / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(library, "add", "-A")
    git(library, "commit", "-q", "-m", "change")


def outputs(work):
    path = work / "output"
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


class OptionsTest(unittest.TestCase):
    def test_off_by_default(self):
        options = mutation.parse_options("false", "80", "", "")
        self.assertFalse(options.enabled)
        self.assertEqual(options.min_covered_msi, 80.0)

    def test_valid_inputs(self):
        options = mutation.parse_options("true", "92.5", "src/Security/*=95\nsrc/Crypto/*.php = 100, lib/*=0", "origin/main")
        self.assertEqual(options.paths, (("src/Security/*", 95.0), ("src/Crypto/*.php", 100.0), ("lib/*", 0.0)))
        self.assertEqual(options.diff_base, "origin/main")
        self.assertEqual(options.min_covered_msi, 92.5)

    def test_a_commit_sha_is_a_valid_base(self):
        self.assertEqual(mutation.parse_options("true", "80", "", "a" * 40).diff_base, "a" * 40)

    def test_the_boolean_must_be_true_or_false(self):
        with self.assertRaisesRegex(mutation.MutationError, "input mutation must be true or false"):
            mutation.parse_options("yes", "80", "", "")

    def test_the_threshold_is_a_percentage(self):
        for value in ("", "101", "-1", "80%", "eighty", "80.123", "1e2", "080"):
            with self.subTest(value=value), self.assertRaisesRegex(mutation.MutationError, "mutation-min-covered-msi"):
                mutation.parse_options("true", value, "", "")
        for value in ("0", "100", "100.00", "99.99", "5"):
            with self.subTest(value=value):
                mutation.parse_options("true", value, "", "")

    def test_mutation_paths_items_must_be_glob_equals_msi(self):
        for value in ("src/*", "=90", "src/*=", "src/*=101", "/abs/*=90", "../up/*=90", "src/../x=90",
                      "-x=90", "src dir/*=90", "src/*=9=0"):
            with self.subTest(value=value), self.assertRaisesRegex(mutation.MutationError, "mutation-paths"):
                mutation.parse_options("true", "80", value, "")

    def test_mutation_paths_refuses_a_glob_twice(self):
        with self.assertRaisesRegex(mutation.MutationError, "twice"):
            mutation.parse_options("true", "80", "src/*=90\nsrc/*=95", "")

    def test_an_at_sign_is_a_valid_base_character(self):
        for value in ("origin/release@2", "origin/user@feature"):
            with self.subTest(value=value):
                self.assertEqual(mutation.parse_options("true", "80", "", value).diff_base, value)

    def test_the_base_must_be_a_plain_revision(self):
        for value in ("-x", "origin/..", "a..b", "main.lock", "origin/", "a b", "$(id)", "@", "@{-1}",
                      "main@{upstream}", "main@{1}", "origin/main@{2026-01-01}"):
            with self.subTest(value=value), self.assertRaisesRegex(mutation.MutationError, "mutation-git-diff-base"):
                mutation.parse_options("true", "80", "", value)

    def test_the_other_inputs_need_mutation_true(self):
        for args in (("false", "90", "", ""), ("false", "80", "src/*=90", ""), ("false", "80", "", "origin/main")):
            with self.subTest(args=args), self.assertRaisesRegex(mutation.MutationError, "need mutation true"):
                mutation.parse_options(*args)
        mutation.parse_options("false", "80.0", "", "")


class PlanTest(unittest.TestCase):
    def plan(self, **values):
        args = argparse.Namespace(**{"mutation": "true", "min_covered_msi": "80", "paths": "", "git_diff_base": "", "dry_run": "true", **values})
        out = io.StringIO()
        with redirect_stdout(out):
            status = mutation.command_plan(args)
        return status, out.getvalue()

    def test_off(self):
        self.assertEqual(self.plan(mutation="false"), (0, "Mutation testing: off.\n"))

    def test_without_a_base_it_reports_no_diff(self):
        status, text = self.plan()
        self.assertEqual(status, 0)
        self.assertIn("Would report no diff and pass", text)

    def test_with_a_base_it_names_the_tool_and_the_thresholds(self):
        status, text = self.plan(git_diff_base="origin/main", paths="src/Security/*=95", dry_run="false")
        self.assertEqual(status, 0)
        self.assertIn(f"Will run Infection {mutation.INFECTION_VERSION}", text)
        self.assertIn("origin/main", text)
        self.assertIn("covered MSI of at least 80; src/Security/* at least 95", text)

    def test_an_invalid_input_fails_main(self):
        out = io.StringIO()
        with redirect_stdout(out):
            status = mutation.main(["plan", "--mutation=true", "--min-covered-msi=200"])
        self.assertEqual(status, 1)
        self.assertIn("::error::input mutation-min-covered-msi", out.getvalue())


class DownloadTest(unittest.TestCase):
    def test_the_checksum_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "tool.phar"
            with self.assertRaisesRegex(mutation.MutationError, "has SHA-256"):
                mutation.download("https://example.invalid/tool.phar", target, "0" * 64, opener_of(b"other"))
            self.assertFalse(target.exists())
            mutation.download("https://example.invalid/tool.phar", target, hashlib.sha256(PHAR).hexdigest(), opener_of(PHAR))
            self.assertEqual(target.read_bytes(), PHAR)

    def test_the_pinned_release_is_exact(self):
        self.assertRegex(mutation.INFECTION_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertRegex(mutation.INFECTION_SHA256, r"^[0-9a-f]{64}$")
        self.assertIn(f"/download/{mutation.INFECTION_VERSION}/infection.phar", mutation.INFECTION_URL)
        self.assertTrue(mutation.INFECTION_URL.startswith("https://github.com/infection/infection/releases/"))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_the_generated_configuration_lists_the_autoload_directories(self):
        library = self.tmp / "lib"
        shutil.copytree(FIXTURES / "mutation-survivor", library)
        config = mutation.write_config(library, self.tmp / "tmp")
        self.assertEqual(config, library / mutation.GENERATED_CONFIG)
        data = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(data["source"]["directories"], ["src"])
        self.assertEqual(data["tmpDir"], str(self.tmp / "tmp"))

    def test_the_configuration_of_the_library_wins(self):
        library = self.tmp / "lib"
        shutil.copytree(FIXTURES / "mutation-survivor", library)
        (library / "infection.json5.dist").write_text("{}", encoding="utf-8")
        self.assertIsNone(mutation.write_config(library, self.tmp / "tmp"))
        self.assertFalse((library / mutation.GENERATED_CONFIG).exists())

    def test_a_library_without_an_autoload_directory_fails(self):
        library = self.tmp / "lib"
        library.mkdir()
        (library / "composer.json").write_text('{"autoload": {"psr-4": {"A\\\\": "missing/"}}}', encoding="utf-8")
        with self.assertRaisesRegex(mutation.MutationError, "no autoload directory"):
            mutation.write_config(library, self.tmp / "tmp")

    def test_the_command_diffs_the_changed_lines_and_gates_the_covered_msi(self):
        options = mutation.parse_options("true", "85.5", "", "origin/main")
        command = mutation.infection_command(Path("/t/infection.phar"), options, Path("/l/.cfg.json5"), Path("/r/i.json"), Path("/r/s.txt"))
        self.assertEqual(command[:3], ["php", "/t/infection.phar", "run"])
        for item in ("--no-interaction", "--configuration=.cfg.json5", "--git-diff-lines", "--git-diff-base=origin/main", "--with-uncovered",
                     "--min-covered-msi=85.5", "--ignore-msi-with-no-mutations", "--logger-json=/r/i.json",
                     "--logger-text=/r/s.txt"):
            self.assertIn(item, command)
        self.assertFalse(any(item.startswith("--configuration") for item in
                             mutation.infection_command(Path("p"), options, None, Path("j"), Path("t"))))

    def test_the_command_leaves_pcov_directory_to_infection(self):
        # Infection 0.35.15 sets pcov.directory to the common base path of
        # its source directories when PHP leaves it unset; any PHP option of
        # the check for it would replace or disable that.
        options = mutation.parse_options("true", "80", "", "origin/main")
        command = " ".join(mutation.infection_command(Path("p"), options, None, Path("j"), Path("t")))
        self.assertNotIn("pcov", command)
        self.assertNotIn("--initial-tests-php-options", command)


class GateTest(unittest.TestCase):
    def mutants(self, library=Path("/lib")):
        log = json.loads(RECORDED_LOG.replace("__LIBRARY__", str(library)))
        return mutation.read_mutants(log, library)

    def test_the_recorded_log_has_survivors_below_the_default(self):
        mutants = self.mutants()
        results = mutation.gates(mutation.parse_options("true", "80", "", "origin/main"), mutants)
        self.assertEqual(results[0].score.covered, 9)
        self.assertEqual(results[0].score.escaped, 5)
        self.assertAlmostEqual(results[0].score.msi, 400 / 9)
        self.assertFalse(results[0].passed)
        self.assertTrue(all(mutant.path == "src/Discount.php" for mutant in mutants))

    def test_uncovered_mutants_are_not_part_of_the_global_covered_msi(self):
        log = json.loads(UNCOVERED_LOG.replace("__LIBRARY__", "/lib"))
        mutants = mutation.read_mutants(log, Path("/lib"))
        self.assertEqual(mutation.uncovered(mutants), 7)
        self.assertTrue(all(m.path == "src/Extra.php" for m in mutants if m.kind == mutation.UNCOVERED_KIND))
        results = mutation.gates(mutation.parse_options("true", "40", "", "origin/main"), mutants)
        self.assertEqual((results[0].metric, results[0].score.covered, results[0].score.escaped), (mutation.COVERED_MSI, 9, 5))
        self.assertAlmostEqual(results[0].msi, 400 / 9)
        self.assertTrue(results[0].passed)

    def test_a_path_group_counts_its_uncovered_mutants_as_not_detected(self):
        # A new file without a test under a stricter path: no covered mutant,
        # so its covered MSI is None, but its MSI (Infection's definition,
        # uncovered mutants included) is 0 and the group fails.
        log = json.loads(UNCOVERED_LOG.replace("__LIBRARY__", "/lib"))
        mutants = mutation.read_mutants(log, Path("/lib"))
        results = mutation.gates(mutation.parse_options("true", "40", "src/Extra.php=95\nsrc/*=40", "origin/main"), mutants)
        extra, everything = results[1], results[2]
        self.assertEqual(extra.metric, mutation.TOTAL_MSI)
        self.assertIsNone(extra.score.msi)
        self.assertEqual((extra.score.total, extra.msi), (7, 0.0))
        self.assertFalse(extra.passed)
        self.assertEqual(everything.score.total, 16)
        self.assertAlmostEqual(everything.msi, 400 / 16)
        self.assertFalse(everything.passed)
        self.assertTrue(results[0].passed)

    def test_the_total_msi_follows_infection(self):
        # Infection: MSI = detected / (detected + escaped + not covered).
        mutants = [mutation.Mutant(kind, "src/A.php", 1, "Plus") for kind in
                   ("killed", "killedByStaticAnalysis", "timeouted", "errored", "syntaxErrors", "escaped", "uncovered", "uncovered")]
        result = mutation.score(mutants)
        self.assertEqual((result.detected, result.escaped, result.uncovered, result.total), (5, 1, 2, 8))
        self.assertAlmostEqual(result.total_msi, 62.5)
        self.assertAlmostEqual(result.msi, 500 / 6)

    def test_a_path_group_has_its_own_threshold(self):
        mutants = [
            mutation.Mutant("killed", "src/Security/Token.php", 3, "Plus"),
            mutation.Mutant("escaped", "src/Security/Token.php", 4, "Minus"),
            mutation.Mutant("killed", "src/Other.php", 1, "Plus"),
            mutation.Mutant("killed", "src/Other.php", 2, "Plus"),
            mutation.Mutant("timeouted", "src/Other.php", 3, "Plus"),
        ]
        options = mutation.parse_options("true", "70", "src/Security/*=90\nsrc/None/*=100", "origin/main")
        results = mutation.gates(options, mutants)
        self.assertEqual([gate.name for gate in results], ["all changed lines", "src/Security/*", "src/None/*"])
        self.assertTrue(results[0].passed)
        self.assertFalse(results[1].passed)
        self.assertEqual(results[1].score.msi, 50.0)
        self.assertTrue(results[2].passed)
        self.assertIsNone(results[2].score.msi)

    def test_star_matches_subdirectories(self):
        self.assertTrue(mutation.matches("src/*", "src/A/B.php"))
        self.assertFalse(mutation.matches("src/*.php", "lib/A.php"))

    def library(self, tmp, autoload='{"psr-4": {"A\\\\": "src/"}}'):
        library = Path(tmp)
        for name in ("src/Security/Token.php", "src/Security/README.md", "tests/TokenTest.php", "vendor/lib/A.php",
                     "lib/B.php", "Root.php"):
            (library / name).parent.mkdir(parents=True, exist_ok=True)
            (library / name).write_text("<?php\n", encoding="utf-8")
        (library / "composer.json").write_text(f'{{"autoload": {autoload}}}', encoding="utf-8")
        return library

    def unmatched(self, library, paths):
        return mutation.unmatched_globs(mutation.parse_options("true", "80", paths, "origin/main"), library)

    def test_a_glob_must_match_a_file_of_the_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = self.library(tmp)
            self.assertEqual(
                self.unmatched(library, "src/Security/*=95\nsrc/*.php=90\nsrc/security/*=90\nvendor/*=90\nlib/*=90"),
                ["src/security/*", "vendor/*", "lib/*"])
            self.assertEqual(self.unmatched(library, ""), [])

    def test_a_glob_must_match_a_php_file_under_the_source_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = self.library(tmp)
            (library / "composer.json").write_text('{"autoload": {"psr-4": {"A\\\\": "src/"}}}', encoding="utf-8")
            self.assertEqual(
                self.unmatched(library, "tests/*=100\ncomposer.json=100\nsrc/Security/README.md=100\nRoot.php=100\n*Token.php=100"),
                ["tests/*", "composer.json", "src/Security/README.md", "Root.php"])

    def test_the_autoload_root_covers_the_library_but_vendor(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = self.library(tmp, autoload='{"psr-4": {"A\\\\": ""}}')
            self.assertEqual(self.unmatched(library, "Root.php=100\ntests/*=100\nvendor/*=100\ncomposer.json=100"),
                             ["vendor/*", "composer.json"])

    def test_the_infection_configuration_of_the_library_sets_the_source_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = self.library(tmp)
            (library / "infection.json5.dist").write_text("""{
                // JSON5, as Infection reads it
                $schema: 'vendor/infection/infection/resources/schema.json',
                source: {directories: ['./lib/', "src/Security"], excludes: [],},
                timeout: 1e1,
                /* minMsi: 50, */
            }""", encoding="utf-8")
            self.assertEqual(mutation.source_directories(library), ["lib", "src/Security"])
            self.assertEqual(self.unmatched(library, "lib/*=100\nsrc/Security/*=100\nsrc/Other/*=100"), ["src/Other/*"])
            (library / "infection.json").write_text('{"source": {"directories": ["tests"]}}', encoding="utf-8")
            self.assertEqual(mutation.source_directories(library), ["tests"])

    def test_an_unreadable_infection_configuration_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = self.library(tmp)
            for text, error in (("{source: {directories: [", "not readable JSON5"), ("{'source': {}}", "no source.directories"),
                                ('{"source": {"directories": []}}', "no source.directories"), ("/* open", "not readable JSON5")):
                with self.subTest(text=text):
                    (library / "infection.json5").write_text(text, encoding="utf-8")
                    with self.assertRaisesRegex(mutation.MutationError, f"infection.json5 of the library .*{error}"):
                        self.unmatched(library, "src/*=90")
            self.assertEqual(self.unmatched(library, ""), [])

    def test_json5_keeps_the_strings_intact(self):
        text = """{'a': 'it\\'s "x" // not a comment', b: "/* kept */", c: [1, 2,], d: true, e: null,}"""
        self.assertEqual(json.loads(mutation.json5_to_json(text)),
                         {"a": "it's \"x\" // not a comment", "b": "/* kept */", "c": [1, 2], "d": True, "e": None})

    def test_the_threshold_is_inclusive(self):
        gate = mutation.Gate("x", 50.0, mutation.Score(detected=1, escaped=1))
        self.assertTrue(gate.passed)


class ChangedSourceFilesTest(unittest.TestCase):
    def test_the_diff_lists_the_added_and_modified_php_sources_since_the_merge_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            for name in ("src/A.php", "src/B.php", "src/Gone.php", "tests/ATest.php", "lib/C.php"):
                (library / name).parent.mkdir(parents=True, exist_ok=True)
                (library / name).write_text("<?php\n", encoding="utf-8")
            (library / "composer.json").write_text('{"autoload": {"psr-4": {"A\\\\": "src/"}}}', encoding="utf-8")
            git_library(library, {
                "src/A.php": "<?php\n// changed\n", "src/Sub/New.php": "<?php\nfinal class New_ {}\n",
                "src/notes.md": "x\n", "src/Gone.php": None, "tests/ATest.php": "<?php\n// changed\n", "lib/C.php": "<?php\n// changed\n",
            })
            # A later commit on the base branch is not part of the diff (merge base).
            git(library, "checkout", "-q", "-b", "feature")
            git(library, "checkout", "-q", "base")
            (library / "src/B.php").write_text("<?php\n// on base\n", encoding="utf-8")
            git(library, "commit", "-q", "-am", "base moves")
            git(library, "checkout", "-q", "feature")
            self.assertEqual(sorted(mutation.changed_source_files(library, "base")), ["src/A.php", "src/Sub/New.php"])


class FixtureLockTest(unittest.TestCase):
    def test_the_red_fixture_installs_from_its_lock(self):
        # The red job runs composer install from this lock: phpunit ^12, as
        # composer.json declares, for PHP 8.3 and later.
        composer = json.loads((FIXTURES / "mutation-survivor" / "composer.json").read_text(encoding="utf-8"))
        lock = json.loads((FIXTURES / "mutation-survivor" / "composer.lock").read_text(encoding="utf-8"))
        self.assertRegex(lock["content-hash"], r"^[0-9a-f]{32}$")
        self.assertEqual(lock["packages"], [])
        self.assertEqual(lock["platform"], {"php": composer["require"]["php"]})
        versions = {package["name"]: package["version"] for package in lock["packages-dev"]}
        self.assertEqual(composer["require-dev"], {"phpunit/phpunit": "^12.0"})
        self.assertRegex(versions["phpunit/phpunit"], r"^12\.\d+\.\d+$")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.library = self.tmp / "lib"
        shutil.copytree(FIXTURES / "mutation-survivor", self.library)
        self.commands = []
        self.opener = opener_of(PHAR)
        patcher = mock.patch.object(mutation, "INFECTION_SHA256", hashlib.sha256(PHAR).hexdigest())
        patcher.start()
        self.addCleanup(patcher.stop)

    def runner(self, log=RECORDED_LOG, status=None):
        def run(command, cwd):
            self.commands.append((command, cwd))
            self.assertTrue((Path(cwd) / mutation.GENERATED_CONFIG).is_file())
            if log is not None:
                target = next(item.split("=", 1)[1] for item in command if item.startswith("--logger-json="))
                Path(target).write_text(log.replace("__LIBRARY__", str(self.library)), encoding="utf-8")
            if status is not None:
                return status
            return 1 if log == RECORDED_LOG else 0
        return run

    def run_check(self, runner, **values):
        out = io.StringIO()
        with redirect_stdout(out):
            status = mutation.command_run(run_args(self.tmp, self.library, **values), self.opener, runner)
        return status, out.getvalue()

    def test_the_red_fixture_fails_and_reports_its_survivors(self):
        status, text = self.run_check(self.runner())
        self.assertEqual(status, 1)
        self.assertIn("::error::Mutation testing failed", text)
        values = outputs(self.tmp)
        self.assertEqual(values["mutation-result"], "fail")
        self.assertEqual(values["mutation-covered-msi"], "44.44")
        self.assertEqual(values["mutation-survivors"], "5")
        self.assertEqual(values["mutation-uncovered"], "0")
        self.assertEqual(values["mutation-report"], str((self.tmp / "work" / "report").resolve()))
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIn("| `all changed lines` | covered MSI | 9 | 5 | 0 | 44.44 | 80 | fail |", summary)
        self.assertIn("- `src/Discount.php:14` GreaterThanOrEqualTo", summary)
        self.assertIn("php-library-check-mutation", summary)
        self.assertFalse((self.library / mutation.GENERATED_CONFIG).exists())
        self.assertEqual(self.opener.calls, [mutation.INFECTION_URL])
        self.assertEqual(Path(self.commands[0][1]), self.library)

    def test_uncovered_mutants_are_reported_with_the_survivors(self):
        status, _ = self.run_check(self.runner(log=UNCOVERED_LOG, status=1))
        self.assertEqual(status, 1)
        values = outputs(self.tmp)
        self.assertEqual((values["mutation-result"], values["mutation-survivors"], values["mutation-uncovered"]), ("fail", "5", "7"))
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIn("| `all changed lines` | covered MSI | 9 | 5 | 7 | 44.44 | 80 | fail |", summary)
        self.assertIn("7 uncovered mutant(s)", summary)

    def test_only_uncovered_mutants_pass_and_are_reported(self):
        # Infection fails its own --min-covered-msi with no covered mutant
        # (a covered MSI of 0); the check reports the uncovered lines and passes.
        status, text = self.run_check(self.runner(log=ONLY_UNCOVERED_LOG, status=1))
        self.assertEqual(status, 0, text)
        values = outputs(self.tmp)
        self.assertEqual((values["mutation-result"], values["mutation-covered-msi"], values["mutation-uncovered"]), ("pass", "", "7"))
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIn("nothing to gate", summary)
        self.assertIn("7 uncovered mutant(s): changed lines that no test runs. They are not part of the covered MSI", summary)

    def test_only_uncovered_mutants_fail_a_path_group(self):
        # The same log fails a mutation-paths group that matches the untested file.
        (self.library / "src" / "Extra.php").write_text("<?php\n", encoding="utf-8")
        status, text = self.run_check(self.runner(log=ONLY_UNCOVERED_LOG, status=1), paths="src/Extra.php=95")
        self.assertEqual(status, 1, text)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "fail")
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIn("| `src/Extra.php` | MSI | 7 | 0 | 7 | 0 | 95 | fail |", summary)
        self.assertIn("| `all changed lines` | covered MSI | 0 | 0 | 7 | n/a | 80 | pass |", summary)

    def test_a_failure_with_only_uncovered_mutants_and_a_zero_threshold_is_an_error(self):
        status, text = self.run_check(self.runner(log=ONLY_UNCOVERED_LOG, status=1), min_covered_msi="0")
        self.assertEqual(status, 1)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "error")

    def test_a_low_threshold_passes_the_same_log(self):
        status, _ = self.run_check(self.runner(status=0), min_covered_msi="40")
        self.assertEqual(status, 0)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "pass")

    def test_a_path_threshold_fails_although_the_global_one_passes(self):
        status, _ = self.run_check(self.runner(status=0), min_covered_msi="40", paths="src/Discount.php=50")
        self.assertEqual(status, 1)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "fail")

    def test_a_glob_that_matches_no_file_is_an_error(self):
        status, text = self.run_check(self.runner(), paths="src/Discount.php=50\nsrc/Typo/*=90")
        self.assertEqual(status, 1)
        self.assertIn("mutation-paths: no PHP file under the Infection source directories (src, relative to path) matches 'src/Typo/*'", text)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "error")
        self.assertEqual(self.commands, [])
        self.assertEqual(self.opener.calls, [])

    def test_without_a_base_it_passes_without_downloading(self):
        status, text = self.run_check(self.runner(), git_diff_base="")
        self.assertEqual(status, 0)
        self.assertIn("No diff", text)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.opener.calls, [])
        self.assertEqual(outputs(self.tmp)["mutation-result"], "no-diff")
        self.assertEqual(outputs(self.tmp)["mutation-uncovered"], "0")

    def test_no_mutant_and_no_changed_source_passes(self):
        git_library(self.library, {"README.md": "docs\n", "tests/NewTest.php": "<?php\n"})
        for log in (None, json.dumps({key: [] for key in (*mutation.DETECTED_KINDS, mutation.ESCAPED_KIND, "uncovered")})):
            with self.subTest(log=log):
                (self.tmp / "output").unlink(missing_ok=True)
                status, text = self.run_check(self.runner(log=log, status=0), git_diff_base="base")
                self.assertEqual(status, 0)
                self.assertEqual(outputs(self.tmp)["mutation-result"], "pass")
                self.assertNotIn("::warning::", text)
                self.assertIn("nothing to gate", (self.tmp / "summary.md").read_text(encoding="utf-8"))

    def test_no_mutant_on_a_changed_source_file_warns_and_passes(self):
        git_library(self.library, {"src/Discount.php": "<?php\n// only a comment\n", "src/New.php": "<?php\n"})
        for log in (None, json.dumps({key: [] for key in (*mutation.DETECTED_KINDS, mutation.ESCAPED_KIND, "uncovered")})):
            with self.subTest(log=log):
                (self.tmp / "output").unlink(missing_ok=True)
                status, text = self.run_check(self.runner(log=log, status=0), git_diff_base="base")
                self.assertEqual(status, 0, text)
                values = outputs(self.tmp)
                self.assertEqual((values["mutation-result"], values["mutation-survivors"]), ("no-mutants", "0"))
                self.assertIn("::warning::Infection generated no mutant although the diff changes 2 PHP file(s) under "
                              "the source directories (src/Discount.php, src/New.php)", text)
                token = re.search(r"^::stop-commands::([0-9a-f]{32})$", text, re.M).group(1)
                self.assertLess(text.index(f"\n::{token}::\n"), text.index("::warning::"))
                self.assertIn("source.excludes", (self.tmp / "summary.md").read_text(encoding="utf-8"))

    def test_no_mutant_with_a_failure_of_infection_is_an_error(self):
        empty = json.dumps({key: [] for key in (*mutation.DETECTED_KINDS, mutation.ESCAPED_KIND, "uncovered")})
        status, text = self.run_check(self.runner(log=empty, status=1))
        self.assertEqual(status, 1)
        self.assertIn("Infection failed with exit code 1 and generated no mutant", text)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "error")

    def test_no_mutant_outside_a_git_checkout_is_an_error(self):
        status, text = self.run_check(self.runner(log=None, status=0))
        self.assertEqual(status, 1)
        self.assertIn("git merge-base origin/main failed", text)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "error")

    def test_a_failure_of_infection_without_a_report_fails(self):
        status, text = self.run_check(self.runner(log=None, status=1))
        self.assertEqual(status, 1)
        self.assertIn("wrote no report", text)
        self.assertEqual(outputs(self.tmp)["mutation-result"], "error")
        self.assertFalse((self.library / mutation.GENERATED_CONFIG).exists())

    def test_a_failure_of_infection_above_the_threshold_is_an_error(self):
        status, text = self.run_check(self.runner(status=2), min_covered_msi="10")
        self.assertEqual(status, 1)
        self.assertIn("although the covered MSI reached the threshold", text)

    def test_a_checksum_mismatch_runs_nothing(self):
        self.opener = opener_of(b"tampered")
        status, text = self.run_check(self.runner())
        self.assertEqual(status, 1)
        self.assertIn("has SHA-256", text)
        self.assertEqual(self.commands, [])

    def test_off_does_nothing(self):
        status, _ = self.run_check(self.runner(), mutation="false", git_diff_base="")
        self.assertEqual(status, 0)
        self.assertEqual(outputs(self.tmp), {})


class WorkflowCommandTest(unittest.TestCase):
    def test_tool_text_is_printed_with_the_workflow_commands_stopped(self):
        texts = []
        for _ in range(2):
            out = io.StringIO()
            with redirect_stdout(out):
                mutation.print_untrusted("line\n::error::injected\n::endgroup::")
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
        self.assertEqual(mutation.escape_data("a\r\n::error::b 100%"), "a%0D%0A::error::b 100%25")


if __name__ == "__main__":
    unittest.main()
