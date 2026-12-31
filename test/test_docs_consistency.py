#!/usr/bin/env python3
"""Guard README claims against the workflow, scripts and test coverage.

The user-facing docs make concrete promises about configuration coverage,
test prerequisites, output preservation and sample selection; these tests
keep the README aligned with the code and executed tests it describes.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fin:
        return fin.read()


README_TEXT = _read("README.md")
MAIN_TEXT = _read("main.oxoflow")
PORTING_TEXT = _read("PORTING.md")
PIPELINE_COMPLETION_TEXT = _read("scripts", "pipeline_completion.sh")
RUN_SH_TEXT = _read("test", "run.sh")
ENV_AUDIT_TEXT = _read("test", "env_pin_audit.py")
LIB_TEXT = _read("test", "lib_preserve.sh")
PRESERVE_TEST_TEXT = _read("test", "preserve_outputs_test.sh")


def _section(text, heading_pattern):
    match = re.search(heading_pattern, text, re.MULTILINE)
    if not match:
        raise AssertionError("heading not found: %s" % heading_pattern)
    start = match.end()
    next_heading = re.search(r"^#{2,3}\s+", text[start:], re.MULTILINE)
    end = start + next_heading.start() if next_heading else len(text)
    return text[start:end]


def _parse_value(raw):
    raw = raw.strip()
    table = re.match(r'^\{\s*default\s*=\s*(".*?"|[^,\s}]+)', raw)
    if table:
        return _parse_value(table.group(1))
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1]
    return raw


def _parse_main_config(text):
    values = {}
    in_config = False
    subtable = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^\[config\]\s*$", line):
            in_config = True
            subtable = None
            continue
        match = re.match(r"^\[config\.([A-Za-z_][A-Za-z0-9_]*)\]\s*$", line)
        if match:
            if in_config:
                subtable = match.group(1)
                values[subtable] = None
            continue
        if line.startswith("["):
            in_config = False
            subtable = None
            continue
        if not in_config:
            continue
        stripped = line.strip()
        if subtable is not None:
            match = re.match(r'^default\s*=\s*(".*?"|\S+)', stripped)
            if match and values[subtable] is None:
                values[subtable] = _parse_value(match.group(1))
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", stripped)
        if match:
            values[match.group(1)] = _parse_value(match.group(2))
    return values


def _readme_config_rows(text):
    section = _section(text, r"^### Configuration\s*$")
    rows = {}
    for line in section.splitlines():
        match = re.match(r"^\|\s*`([A-Za-z_][A-Za-z0-9_]*)`\s*\|\s*([^|]*)\|", line)
        if not match:
            continue
        key = match.group(1)
        default = match.group(2).strip().strip("`").strip()
        if default == "(empty)":
            default = ""
        if key in rows:
            raise AssertionError("duplicate README [config] table row: %s" % key)
        rows[key] = default
    return rows


class ReadmeConfigTableTest(unittest.TestCase):
    def test_config_table_covers_all_main_config_keys_and_defaults(self):
        main_values = _parse_main_config(MAIN_TEXT)
        rows = _readme_config_rows(README_TEXT)
        self.assertNotIn(None, main_values.values(), "unparsed config default")
        missing = sorted(set(main_values) - set(rows))
        extra = sorted(set(rows) - set(main_values))
        self.assertEqual(
            set(rows), set(main_values),
            "README [config] table differs from main.oxoflow: missing=%s extra=%s"
            % (missing, extra),
        )
        mismatches = {
            key: (rows[key], main_values[key])
            for key in main_values
            if rows[key] != main_values[key]
        }
        self.assertFalse(
            mismatches,
            "README [config] defaults differ from main.oxoflow: %s" % mismatches,
        )


class ReadmeSuiteDescriptionTest(unittest.TestCase):
    def test_consistency_checks_claimed_in_readme_exist_in_the_suite(self):
        test_section = _section(README_TEXT, r"^## Test\s*$")
        self.assertIn("workflow/metadata consistency", test_section)
        self.assertIn("README/config consistency", test_section)
        # run.sh runs the workflow/metadata inline assertions and unittest
        # discovery (which includes this README consistency module).
        self.assertIn("workflow/metadata consistency", RUN_SH_TEXT)
        self.assertRegex(
            RUN_SH_TEXT,
            r"python3 -m unittest discover -s test -p 'test_\*\.py'",
        )
        self.assertIn("python3 test/env_pin_audit.py", RUN_SH_TEXT)


class ReadmeTestPrerequisitesTest(unittest.TestCase):
    def test_python_311_requirement_matches_run_sh_and_env_audit(self):
        requirements = _section(
            README_TEXT, r"^###\s+\d+\.\s+Requirements\s*$"
        )
        test_section = _section(README_TEXT, r"^## Test\s*$")
        for label, section in (
            ("Requirements", requirements),
            ("Test", test_section),
        ):
            self.assertRegex(
                section, r"Python\s*>=\s*3\.11",
                "%s must document Python >= 3.11" % label,
            )
            self.assertIn(
                "tomllib", section,
                "%s must mention the tomllib prerequisite" % label,
            )
        # test/run.sh guards the interpreter up front; env_pin_audit.py has a
        # clear direct-invocation error instead of a bare ModuleNotFoundError.
        self.assertRegex(
            RUN_SH_TEXT,
            r"python3\s+-c\s+'import tomllib'",
        )
        self.assertRegex(
            ENV_AUDIT_TEXT,
            r"requires Python >= 3\.11 \(tomllib\)",
        )


class ReadmeOutputPreservationTest(unittest.TestCase):
    def test_backup_location_and_failure_injection_claims_match_reality(self):
        match = re.search(
            r"\*\*Non-destructive:\*\*(.*?)(?=\n\n## |\Z)",
            README_TEXT,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "Non-destructive README paragraph missing")
        paragraph = " ".join(match.group(1).split())
        self.assertIn("checkout's parent directory", paragraph)
        self.assertIn("TMPDIR", paragraph)
        self.assertIn(".oxo-test-backup", paragraph)
        self.assertRegex(
            paragraph,
            r"backup-creation and restore failure injection through the real "
            r"`test/run\.sh`",
        )
        # lib_preserve.sh creates the backup in the checkout parent dir with
        # the TMPDIR fallback described in the README.
        self.assertIn("$parent/.oxo-test-backup.XXXXXX", LIB_TEXT)
        self.assertIn("${TMPDIR:-/tmp}/oxo-test-backup.XXXXXX", LIB_TEXT)
        # Both injected failures are exercised through the real test/run.sh,
        # and the direct-helper tests named in the README exist.
        self.assertIn(".inject-backup-fail", PRESERVE_TEST_TEXT)
        self.assertIn(".inject-restore-fail", PRESERVE_TEST_TEXT)
        self.assertRegex(
            PRESERVE_TEST_TEXT,
            r"# 9d\. Backup-creation failure through the actual test/run\.sh",
        )
        self.assertIn("copy-fallback", PRESERVE_TEST_TEXT)
        self.assertIn("empty OXO_PRESERVE_PATHS", PRESERVE_TEST_TEXT)


class ReadmeSelectionScopeTest(unittest.TestCase):
    def test_selected_override_description_matches_check_ids_behavior(self):
        flat = " ".join(README_TEXT.split())
        self.assertIn("names must be in the selected sheet/groups", flat)
        self.assertNotIn("names must exist in the ids file and groups", flat)
        # --selected may name an id that is absent from the validated input
        # file; the input is still validated in full by check_ids.
        with tempfile.TemporaryDirectory() as tmp:
            ids = os.path.join(tmp, "ids.txt")
            out = os.path.join(tmp, "out.txt")
            sra = os.path.join(tmp, "sra.txt")
            pride = os.path.join(tmp, "pride.txt")
            with open(ids, "w", encoding="utf-8") as fout:
                fout.write("SRR1\n")
            proc = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ROOT, "scripts", "check_ids.py"),
                    ids, out, sra, pride,
                    "--selected", "SRX9504942",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(out, encoding="utf-8") as fin:
                self.assertEqual(fin.read().splitlines(), ["SRX9504942"])


class ReadmeLifecycleHookAccuracyTest(unittest.TestCase):
    @staticmethod
    def _flat(text):
        # Drop leading comment markers and inline-code backticks so a phrase
        # wrapped across commented/formatted lines stays contiguous.
        uncommented = re.sub(r"(?m)^\s*#\s*", "", text).replace("`", "")
        return " ".join(uncommented.split())

    def test_lifecycle_hook_docs_scope_rejection_to_cluster_submit(self):
        completion = _section(
            README_TEXT, r"^### Completion notifications.*$"
        )
        flat_completion = self._flat(completion)
        self.assertIn("on_complete", flat_completion)
        self.assertIn("on_error", flat_completion)
        self.assertRegex(
            flat_completion,
            r"standalone oxo-flow cluster submit rejects workflow "
            r"lifecycle hooks",
        )
        self.assertIn("run --profile", flat_completion)
        self.assertIn("execute", flat_completion)
        self.assertNotRegex(
            flat_completion,
            r"(?i)cluster path rejects (?:workflow )?lifecycle hooks|"
            r"lifecycle hooks are unavailable|"
            r"does not support .*lifecycle hooks",
        )
        files = (
            ("README.md", README_TEXT),
            ("PORTING.md", PORTING_TEXT),
            ("main.oxoflow", MAIN_TEXT),
            ("scripts/pipeline_completion.sh", PIPELINE_COMPLETION_TEXT),
            ("test/run.sh", RUN_SH_TEXT),
        )
        accepted = (
            "standalone cluster submit rejects",
            "standalone oxo-flow cluster submit rejects",
        )
        for label, text in files:
            flat = self._flat(text)
            self.assertTrue(
                any(phrase in flat for phrase in accepted),
                "%s should state that standalone cluster submit rejects "
                "workflow lifecycle hooks" % label,
            )
            self.assertIn(
                "run --profile", flat,
                "%s should mention that run --profile executes hooks if "
                "declared" % label,
            )
            self.assertNotRegex(
                flat,
                r"(?i)cluster path rejects workflow lifecycle hooks|"
                r"engine's cluster path rejects|"
                r"lifecycle hooks are unavailable|"
                r"does not support .*lifecycle hooks",
                "%s should not claim the engine or cluster path lacks "
                "lifecycle hooks" % label,
            )
            self.assertNotIn(
                "#1599", text, "%s has an internal issue reference" % label
            )
        flat_main = self._flat(MAIN_TEXT)
        self.assertGreaterEqual(
            flat_main.count("standalone cluster submit rejects"), 2,
            "both main.oxoflow lifecycle-hook comments should name "
            "standalone cluster submit",
        )
        flat_porting = self._flat(PORTING_TEXT)
        self.assertIn("on_complete", flat_porting)
        self.assertIn("on_error", flat_porting)

    def test_engine_runs_hooks_on_run_and_profile_and_rejects_cluster_submit(self):
        configured = os.environ.get("OXO") or "oxo-flow"
        oxo = shutil.which(configured)
        if not oxo and os.path.exists(configured):
            oxo = configured
        if not oxo:
            self.skipTest("oxo-flow not available for lifecycle-hook guard")

        def make_case(root, name, workflow_body):
            case_dir = os.path.join(root, name)
            home = os.path.join(case_dir, "home")
            tmpdir = os.path.join(case_dir, "tmp")
            os.makedirs(home)
            os.makedirs(tmpdir)
            env = os.environ.copy()
            env["HOME"] = home
            env["TMPDIR"] = tmpdir
            workflow = os.path.join(case_dir, name + ".oxoflow")
            with open(workflow, "w", encoding="utf-8") as fout:
                fout.write(workflow_body)
            return case_dir, env, workflow

        hooks = (
            'on_complete = "echo COMPLETE > done.marker"\n'
            'on_error = "echo ERROR > err.marker"\n'
        )
        success_rule = (
            "[[rules]]\n"
            'name = "hello"\n'
            'shell = "echo hi > out.txt"\n'
            'output = ["out.txt"]\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir, ok_env, ok_wf = make_case(
                tmp, "ok",
                "[workflow]\n"
                'name = "hookcheck"\n'
                'version = "1.0.0"\n' + hooks + "\n" + success_rule,
            )
            validate = subprocess.run(
                [oxo, "validate", ok_wf], cwd=ok_dir, env=ok_env,
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(
                validate.returncode, 0, validate.stdout + validate.stderr
            )
            run_ok = subprocess.run(
                [oxo, "run", ok_wf, "--skip-env-setup"], cwd=ok_dir,
                env=ok_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(
                run_ok.returncode, 0, run_ok.stdout + run_ok.stderr
            )
            with open(os.path.join(ok_dir, "done.marker"), encoding="utf-8") as fin:
                self.assertEqual(fin.read().strip(), "COMPLETE")

            fail_dir, fail_env, fail_wf = make_case(
                tmp, "fail",
                "[workflow]\n"
                'name = "hookcheck-fail"\n'
                'version = "1.0.0"\n' + hooks + "\n"
                "[[rules]]\n"
                'name = "boom"\n'
                'shell = "echo failing >&2; exit 3"\n',
            )
            run_fail = subprocess.run(
                [oxo, "run", fail_wf, "--skip-env-setup"], cwd=fail_dir,
                env=fail_env, capture_output=True, text=True, timeout=120,
            )
            self.assertNotEqual(
                run_fail.returncode, 0, run_fail.stdout + run_fail.stderr
            )
            with open(os.path.join(fail_dir, "err.marker"), encoding="utf-8") as fin:
                self.assertEqual(fin.read().strip(), "ERROR")

            # run --profile is a cluster path that supports lifecycle hooks:
            # accept the workflow at dry-run and execute on_error when the
            # injected sbatch failure aborts the submit.
            profile_dir, profile_env, profile_wf = make_case(
                tmp, "profile",
                "[workflow]\n"
                'name = "hookcheck-profile"\n'
                'version = "1.0.0"\n' + hooks + "\n" + success_rule,
            )
            os.makedirs(os.path.join(profile_dir, "profiles"))
            with open(
                os.path.join(profile_dir, "profiles", "slurm.toml"),
                "w", encoding="utf-8",
            ) as fout:
                fout.write(
                    '[cluster]\nbackend = "slurm"\npartition = "test"\n'
                )
            stub_bin = os.path.join(profile_dir, "bin")
            os.makedirs(stub_bin)
            sbatch = os.path.join(stub_bin, "sbatch")
            with open(sbatch, "w", encoding="utf-8") as fout:
                fout.write(
                    '#!/bin/sh\necho "injected sbatch failure" >&2\nexit 1\n'
                )
            os.chmod(sbatch, 0o755)
            profile_env["PATH"] = stub_bin + os.pathsep + profile_env["PATH"]
            profile_dry = subprocess.run(
                [oxo, "dry-run", profile_wf, "--profile", "slurm"],
                cwd=profile_dir, env=profile_env,
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(
                profile_dry.returncode, 0,
                profile_dry.stdout + profile_dry.stderr,
            )
            profile_run = subprocess.run(
                [oxo, "run", profile_wf, "--profile", "slurm",
                 "--skip-env-setup"],
                cwd=profile_dir, env=profile_env,
                capture_output=True, text=True, timeout=120,
            )
            self.assertNotEqual(
                profile_run.returncode, 0,
                profile_run.stdout + profile_run.stderr,
            )
            with open(
                os.path.join(profile_dir, "err.marker"), encoding="utf-8"
            ) as fin:
                self.assertEqual(fin.read().strip(), "ERROR")

            # Standalone cluster submit rejects workflow lifecycle hooks.
            cluster_dir, cluster_env, cluster_wf = make_case(
                tmp, "cluster",
                "[workflow]\n"
                'name = "hookcheck-cluster"\n'
                'version = "1.0.0"\n' + hooks + "\n" + success_rule,
            )
            cluster = subprocess.run(
                [oxo, "cluster", "submit", "--backend", "slurm",
                 "--dry-run", cluster_wf],
                cwd=cluster_dir, env=cluster_env,
                capture_output=True, text=True, timeout=120,
            )
            cluster_text = cluster.stdout + cluster.stderr
            self.assertNotEqual(cluster.returncode, 0, cluster_text)
            self.assertIn("on_complete", cluster_text)
            self.assertIn("cluster submit", cluster_text)
            self.assertIn("not supported", cluster_text)


class ReadmeDownloadMethodScopeTest(unittest.TestCase):
    UPSTREAM_COMMIT = "a41a9e370a3731188c713ac1a374ea10084f2491"
    UPSTREAM_VALUES = ("aspera", "aws", "fastq-dl", "ftp", "sratools")
    SUPPORTED = ["ftp", "sratools", "aspera", "fastq-dl"]

    def test_scope_table_and_fail_fast_claims_match_code_and_metadata(self):
        section = _section(README_TEXT, r"^## Download method scope\s*$")
        for value in self.UPSTREAM_VALUES:
            self.assertIn("`%s`" % value, section)
        self.assertIn(self.UPSTREAM_COMMIT, section)
        self.assertIn("https://github.com/nf-core/fetchngs", section)
        self.assertRegex(section, r"`aws`\s*\|\s*\*\*not ported")
        self.assertIn(
            "invalid value 'aws' for config 'download_method'. "
            "Allowed: [ftp, sratools, aspera, fastq-dl]",
            section,
        )
        self.assertIn("any other string", section)
        self.assertIn("mutation self-tests", section)

        match = re.search(
            r'^download_method\s*=\s*\{\s*default\s*=\s*"ftp",'
            r'\s*choices\s*=\s*\[([^\]]*)\]\s*\}',
            MAIN_TEXT, re.MULTILINE,
        )
        self.assertIsNotNone(match)
        self.assertEqual(re.findall(r'"([^"]+)"', match.group(1)), self.SUPPORTED)

        metadata = json.loads(_read("metadata.json"))
        excluded = " ".join(metadata["excluded"])
        self.assertIn("--download_method aws", excluded)
        self.assertIn(self.UPSTREAM_COMMIT, excluded)
        self.assertIn("invalid value 'aws'", excluded)
        self.assertIn("non-zero exit before any rule is planned", excluded)
        not_applicable = " ".join(metadata["not_applicable"])
        self.assertIn("force_sratools_download", not_applicable)
        self.assertIn("publish_dir_mode", not_applicable)

        # The porting notes carry the same fail-fast boundary.
        self.assertIn("download method selection", PORTING_TEXT)
        self.assertIn("invalid value '<value>'", PORTING_TEXT)
        self.assertIn("force_sratools_download", PORTING_TEXT)


if __name__ == "__main__":
    unittest.main()
