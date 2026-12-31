#!/usr/bin/env python3
"""Static + executed contract tests for the download completion manifests.

Every file-producing download rule declares a per-instance completion
manifest as its rule output (keyed by {sample}) so the engine can skip an
unchanged sample instead of re-running and re-md5ing every FastQ, while a
failed run clears the previous manifest and fails closed. These tests guard
the rule/output wiring, the bounded helper contract, and mutation
revert-sensitivity.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import port_testlib as T  # noqa: E402

ROOT = Path(T.ROOT)
SCRIPTS = ROOT / "scripts"

DOWNLOAD_RULES = {
    "sra_fastq_ftp": "ngs/manifests/{sample}.sra_fastq_ftp.tsv",
    "sra_prefetch": "ngs/manifests/{sample}.sra_prefetch.tsv",
    "sra_fastq_sratools": "ngs/manifests/{sample}.sra_fastq_sratools.tsv",
    "sra_fastq_fastqdl": "ngs/manifests/{sample}.sra_fastq_fastqdl.tsv",
    "sra_prefetch_fallback": "ngs/manifests/{sample}.sra_prefetch_fallback.tsv",
    "sra_fastq_sratools_fallback": "ngs/manifests/{sample}.sra_fastq_sratools_fallback.tsv",
    "sra_prefetch_dbgap": "ngs/manifests/{sample}.sra_prefetch_dbgap.tsv",
    "sra_fastq_sratools_dbgap": "ngs/manifests/{sample}.sra_fastq_sratools_dbgap.tsv",
    "sra_fastq_aspera": "ngs/manifests/{sample}.sra_fastq_aspera.tsv",
    "sra_fastq_ftp_aspera_fallback": "ngs/manifests/{sample}.sra_fastq_ftp_aspera_fallback.tsv",
    "pride_download": "proteomics/manifests/{sample}.pride_download.tsv",
}
SCRIPT_RULES = {
    "sra_prefetch_fallback",
    "sra_fastq_sratools_fallback",
    "sra_prefetch_dbgap",
    "sra_fastq_sratools_dbgap",
    "sra_fastq_ftp_aspera_fallback",
}


def parse_rules(text):
    rules = {}
    blocks = re.split(r"^\[\[rules\]\]\s*$", text, flags=re.M)[1:]
    for block in blocks:
        name = re.search(r'^name = "([^"]+)"', block, re.M)
        if not name:
            continue
        outputs = re.search(r"^output = \[(.*?)\]", block, re.M | re.S)
        shell = re.search(r'^shell = ("""(?:.*?)"""|"(?:[^"\\]|\\.)*")', block, re.M | re.S)
        rules[name.group(1)] = {
            "block": block,
            "output": outputs.group(1) if outputs else "",
            "shell": shell.group(1) if shell else "",
        }
    return rules


def check_contract(text):
    rules = parse_rules(text)
    assert "output = []" not in text, "a rule declares no outputs"
    for name, expected in DOWNLOAD_RULES.items():
        rule = rules[name]
        outputs = re.findall(r'"([^"]+)"', rule["output"])
        assert outputs == ["{config.out_dir}/" + expected], (name, outputs)
        assert "{sample}" in outputs[0], (name, "manifest output is not keyed by {sample}")
        shell = rule["shell"]
        if name in SCRIPT_RULES:
            assert '--manifest \\"{output[0]}\\"' in shell, (name, "script call lacks --manifest")
            assert "manifest_begin" not in shell, (name, "inline manifest call on a script rule")
        else:
            assert 'source scripts/download_manifest.sh' in shell, name
            assert f'manifest_begin "{{output[0]}}" "{{sample}}"' in shell or \
                f'manifest_begin "$manifest_path" "{{sample}}"' in shell, name
            assert "manifest_finish" in shell, name
            assert ("trap manifest_cleanup EXIT" in shell or
                    ("trap cleanup_download EXIT" in shell and
                     "manifest_cleanup" in shell)), name
    # No non-download rule gained a manifest output.
    for name, rule in rules.items():
        if name not in DOWNLOAD_RULES:
            assert "manifests/" not in rule["output"], name
    # Non-empty output guards: helper file rows reject zero-byte files and
    # the FastQ/run-info/mergers rules reject empty outputs before moving
    # them into place.
    helper = (SCRIPTS / "download_manifest.sh").read_text(encoding="utf-8")
    assert '[ -s "$file" ]' in helper, "manifest_add_file does not require non-empty files"
    assert "manifest file is empty" in helper
    for name in ("sra_fastq_sratools", "sra_fastq_fastqdl"):
        assert '[ -s "$f" ]' in rules[name]["shell"], name
    fastqdl = rules["sra_fastq_fastqdl"]["shell"]
    assert '[ ! -s "${run_id}-run-info.tsv" ]' in fastqdl
    assert '[ ! -s "${run_id}-run-mergers.tsv" ]' in fastqdl
    # The PRIDE cleanup trap must be installed before any setup work that can
    # fail (manifest_begin already removed the old manifest).
    pride = rules["pride_download"]["shell"]
    begin = pride.index("manifest_begin")
    trap = pride.index("trap cleanup_download EXIT", begin)
    for setup in ('mkdir -p "$parent"', 'mktemp "$parent/.pride_'):
        assert trap < pride.index(setup, begin), ("pride_download trap after setup", setup)
    # Helper scripts require --manifest and clean their temp on failure.
    for script in ("sra_prefetch_runs.sh", "sra_fastq_sratools_runs.sh",
                   "sra_fastq_ftp_aspera_runs.sh"):
        body = (SCRIPTS / script).read_text(encoding="utf-8")
        assert "set -euo pipefail" in body, script
        assert "--manifest" in body, script
        assert "--manifest is required" in body, script
        assert "manifest_begin" in body and "manifest_finish" in body, script
        assert "trap manifest_cleanup EXIT" in body, script
        if script == "sra_fastq_sratools_runs.sh":
            assert '[ -s "$f" ]' in body, script
    # Every download manifest header carries the sample name. Inline rules
    # pass {sample}; script rules pass it as --sample (ftp fallback) or
    # derive it from the per-sample sra-dir basename.
    ftp_fallback = rules["sra_fastq_ftp_aspera_fallback"]["shell"]
    assert '--sample \\"{sample}\\"' in ftp_fallback, (
        "sra_fastq_ftp_aspera_fallback script call lacks --sample {sample}")
    ftp_script = (SCRIPTS / "sra_fastq_ftp_aspera_runs.sh").read_text(encoding="utf-8")
    assert "--sample is required" in ftp_script
    assert 'manifest_begin "$manifest" "$sample"' in ftp_script
    for script in ("sra_prefetch_runs.sh", "sra_fastq_sratools_runs.sh"):
        body = (SCRIPTS / script).read_text(encoding="utf-8")
        assert 'manifest_begin "$manifest" "$(basename "$sra_dir")"' in body, script


class ManifestContractTest(unittest.TestCase):
    def test_rule_outputs_and_helper_wiring(self):
        check_contract(T.MAIN_TEXT)

    def test_mutation_revert_sensitivity(self):
        original = T.MAIN_TEXT
        mutations = {
            "restore_output_empty": (
                'output = ["{config.out_dir}/ngs/manifests/{sample}.sra_fastq_ftp.tsv"]',
                "output = []",
            ),
            "drop_manifest_finish": (
                "done\nmanifest_finish\ntrap - EXIT\n\"\"\"\nretries = 2\n\n"
                "[rules.resources]\n# Upstream 2.0.0: process_single",
                "done\ntrap - EXIT\n\"\"\"\nretries = 2\n\n"
                "[rules.resources]\n# Upstream 2.0.0: process_single",
            ),
            "drop_script_manifest_arg": (
                'bash scripts/sra_prefetch_runs.sh --fallback --manifest \\"{output[0]}\\" ',
                'bash scripts/sra_prefetch_runs.sh --fallback ',
            ),
            "unkeyed_manifest": (
                'output = ["{config.out_dir}/ngs/manifests/{sample}.sra_fastq_aspera.tsv"]',
                'output = ["{config.out_dir}/ngs/manifests/sra_fastq_aspera.tsv"]',
            ),
            "drop_ftp_fallback_sample_arg": (
                'bash scripts/sra_fastq_ftp_aspera_runs.sh --sample \\"{sample}\\" --manifest',
                'bash scripts/sra_fastq_ftp_aspera_runs.sh --manifest',
            ),
        }
        for label, (old, new) in mutations.items():
            with self.subTest(label=label):
                self.assertIn(old, original, f"mutation anchor missing: {label}")
                mutated = original.replace(old, new, 1)
                with self.assertRaises(AssertionError):
                    check_contract(mutated)

    def test_scripts_require_manifest_argument(self):
        for script, args in (
            ("sra_prefetch_runs.sh", ["tsv.tsv", "results/ngs/sra/S1"]),
            ("sra_fastq_sratools_runs.sh",
             ["tsv.tsv", "results/ngs/sra/S1", "results/ngs/fastq"]),
            ("sra_fastq_ftp_aspera_runs.sh", ["tsv.tsv", "results/results"]),
        ):
            with self.subTest(script=script):
                result = subprocess.run(
                    ["bash", str(SCRIPTS / script), *args],
                    cwd=ROOT, capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("--manifest is required", result.stderr)

    def test_ftp_fallback_script_requires_sample_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    "bash",
                    str(SCRIPTS / "sra_fastq_ftp_aspera_runs.sh"),
                    "--manifest",
                    os.path.join(tmp, "manifest.tsv"),
                    "tsv.tsv",
                    os.path.join(tmp, "out"),
                ],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--sample is required", result.stderr)
            self.assertFalse(os.path.exists(os.path.join(tmp, "manifest.tsv")))

    def test_manifest_helper_atomic_finish_and_failure_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = os.path.join(tmp, "manifests", "S1.tsv")
            data = os.path.join(tmp, "file.bin")
            with open(data, "wb") as fh:
                fh.write(b"12345")
            command = (
                'set -euo pipefail; '
                'source scripts/download_manifest.sh; '
                'manifest_begin "$1" "S1"; '
                'trap manifest_cleanup EXIT; '
                'manifest_add_file "ngs/fastq/S1.fastq.gz" "$2" "md5:abc"; '
                'manifest_add "ngs/sra/S1/SRR1" "-" "vdb-validate"; '
                'manifest_finish; trap - EXIT'
            )
            result = subprocess.run(
                ["bash", "-c", command, "bash", manifest, data],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(manifest).read_text().splitlines(), [
                "# fetchngs download manifest v1",
                "# sample\tS1",
                "path\tbytes\tintegrity",
                "ngs/fastq/S1.fastq.gz\t5\tmd5:abc",
                "ngs/sra/S1/SRR1\t-\tvdb-validate",
            ])
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

            # Missing referenced file and an error after begin: the previous
            # published manifest is removed at begin and no temp file leaks.
            fail_cmd = (
                'set -euo pipefail; '
                'source scripts/download_manifest.sh; '
                'manifest_begin "$1"; '
                'trap manifest_cleanup EXIT; '
                'manifest_add_file "ngs/fastq/missing" "$2/missing" "size"'
            )
            result = subprocess.run(
                ["bash", "-c", fail_cmd, "bash", manifest, tmp],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file missing", result.stderr)
            self.assertFalse(Path(manifest).exists(), "failed run left the old manifest")
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

    def test_manifest_add_file_requires_non_empty_and_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = os.path.join(tmp, "manifests", "S1.tsv")
            empty = os.path.join(tmp, "empty.bin")
            ws = os.path.join(tmp, "whitespace.tsv")
            data = os.path.join(tmp, "data.bin")
            Path(empty).write_bytes(b"")
            Path(ws).write_bytes(b" \t\n")
            Path(data).write_bytes(b"12345")
            os.makedirs(os.path.dirname(manifest), exist_ok=True)
            Path(manifest).write_text("STALE\n", encoding="utf-8")

            add_cmd = (
                'set -euo pipefail; source scripts/download_manifest.sh; '
                'manifest_begin "$1" "S1"; trap manifest_cleanup EXIT; '
                'manifest_add_file "ngs/fastq/S1.fastq.gz" "$2" "size"'
            )
            result = subprocess.run(
                ["bash", "-c", add_cmd, "bash", manifest, empty],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file is empty", result.stderr)
            self.assertFalse(Path(manifest).exists(), "failed run left the old manifest")
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

            Path(manifest).write_text("STALE\n", encoding="utf-8")
            result = subprocess.run(
                ["bash", "-c", add_cmd, "bash", manifest, os.path.join(tmp, "missing")],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file missing", result.stderr)
            self.assertFalse(Path(manifest).exists(), "failed run left the old manifest")
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

            # `non-empty` is byte-size > 0 (the `size` token does not validate
            # content): a whitespace-only 3-byte file is accepted and records
            # its exact byte size; real non-empty data passes unchanged.
            success = (
                'set -euo pipefail; source scripts/download_manifest.sh; '
                'manifest_begin "$1" "S1"; trap manifest_cleanup EXIT; '
                'manifest_add_file "ngs/fastq/S1.fastq.gz" "$2" "size"; '
                'manifest_add_file "ngs/metadata/ws-run-info.tsv" "$3" "size"; '
                'manifest_finish; trap - EXIT'
            )
            result = subprocess.run(
                ["bash", "-c", success, "bash", manifest, data, ws],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(manifest).read_text().splitlines()[-2:], [
                "ngs/fastq/S1.fastq.gz\t5\tsize",
                "ngs/metadata/ws-run-info.tsv\t3\tsize",
            ])
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

            # Mutation: reverting `-s` to the old `-f` check accepts a zero-byte
            # file and records a 0-byte manifest row (the defect).
            helper = (SCRIPTS / "download_manifest.sh").read_text(encoding="utf-8")
            self.assertIn('[ -s "$file" ]', helper)
            mutated = helper.replace('[ -s "$file" ]', '[ -f "$file" ]', 1)
            self.assertNotEqual(mutated, helper)
            mutated_helper = Path(tmp) / "mutated_download_manifest.sh"
            mutated_helper.write_text(mutated, encoding="utf-8")
            mutated_manifest = os.path.join(tmp, "mutated_manifests", "S1.tsv")
            mutated_cmd = (
                'set -euo pipefail; source "$1"; '
                'manifest_begin "$2" "S1"; trap manifest_cleanup EXIT; '
                'manifest_add_file "ngs/fastq/S1.fastq.gz" "$3" "size"; '
                'manifest_finish; trap - EXIT'
            )
            result = subprocess.run(
                ["bash", "-c", mutated_cmd, "bash", str(mutated_helper),
                 mutated_manifest, empty],
                cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                Path(mutated_manifest).read_text().splitlines()[-1],
                "ngs/fastq/S1.fastq.gz\t0\tsize",
            )

    def test_manifest_begin_header_write_failures_and_mutation(self):
        # Deterministic per-header-line write-failure injection: a shell
        # function shadows printf, matches the three header formats, writes a
        # partial chunk when requested and returns 1.
        shim = r'''printf() {
    local fmt="${1:-}"
    local line=""
    case "$fmt" in
        '# fetchngs download manifest v1\n') line=1 ;;
        '# sample\t%s\n') line=2 ;;
        'path\tbytes\tintegrity\n') line=3 ;;
    esac
    if [ -n "$line" ] && { [ "${FAIL_HEADER:-}" = "$line" ] || [ "${FAIL_HEADER:-}" = "all" ]; }; then
        if [ "${FAIL_PARTIAL:-0}" = "1" ]; then
            builtin printf 'PARTIAL|'
        fi
        return 1
    fi
    builtin printf "$@"
}
'''
        begin_cmd = shim + (
            "set -euo pipefail\n"
            "source scripts/download_manifest.sh\n"
            'manifest_begin "$1" "S1"\n'
            "echo UNREACHABLE\n"
        )
        for fail_header, partial in (
            ("1", "0"), ("2", "0"), ("2", "1"),
            ("3", "0"), ("3", "1"), ("all", "0"), ("all", "1"),
        ):
            with self.subTest(fail_header=fail_header, partial=partial):
                with tempfile.TemporaryDirectory() as tmp:
                    manifest = os.path.join(tmp, "manifests", "S1.tsv")
                    os.makedirs(os.path.dirname(manifest), exist_ok=True)
                    Path(manifest).write_text("STALE\n", encoding="utf-8")
                    env = dict(os.environ, FAIL_HEADER=fail_header, FAIL_PARTIAL=partial)
                    result = subprocess.run(
                        ["bash", "-c", begin_cmd, "bash", manifest],
                        cwd=ROOT, capture_output=True, text=True, env=env,
                    )
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertNotIn("UNREACHABLE", result.stdout)
                    self.assertFalse(Path(manifest).exists(), "failed begin left old manifest")
                    self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])

        # Mutation: restoring the old unchecked header group (separate printf
        # statements inside `if ! { ...; }`, no `&&`) swallows the line-2
        # failure and publishes the partial header with rc 0.
        helper = (SCRIPTS / "download_manifest.sh").read_text(encoding="utf-8")
        start = helper.index("    if ! {\n")
        end_marker = "\n    fi\n}\n"
        end = helper.index(end_marker, start) + len(end_marker)
        old_header_bug = r'''    if ! {
        printf '# fetchngs download manifest v1\n'
        if [ -n "$MANIFEST_SAMPLE" ]; then
            printf '# sample\t%s\n' "$MANIFEST_SAMPLE"
        fi
        printf 'path\tbytes\tintegrity\n'
    } > "$MANIFEST_TMP"; then
        rm -f "$MANIFEST_TMP"
        return 1
    fi
}
'''
        mutated = helper[:start] + old_header_bug + helper[end:]
        self.assertNotEqual(mutated, helper)
        with tempfile.TemporaryDirectory() as tmp:
            mut_helper = Path(tmp) / "mutated_download_manifest.sh"
            mut_helper.write_text(mutated, encoding="utf-8")
            manifest = os.path.join(tmp, "manifests", "S1.tsv")
            os.makedirs(os.path.dirname(manifest), exist_ok=True)
            Path(manifest).write_text("STALE\n", encoding="utf-8")
            command = shim + (
                "set -euo pipefail\n"
                'source "$1"\n'
                'manifest_begin "$2" "S1"\n'
                "manifest_finish\n"
                "echo PUBLISHED\n"
            )
            env = dict(os.environ, FAIL_HEADER="2", FAIL_PARTIAL="1")
            result = subprocess.run(
                ["bash", "-c", command, "bash", str(mut_helper), manifest],
                cwd=ROOT, capture_output=True, text=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PUBLISHED", result.stdout)
            lines = Path(manifest).read_text().splitlines()
            self.assertEqual(lines[:2], [
                "# fetchngs download manifest v1",
                "PARTIAL|path\tbytes\tintegrity",
            ])
            self.assertEqual(list(Path(manifest).parent.glob("*.tmp.*")), [])


if __name__ == "__main__":
    unittest.main()
