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
    # Helper scripts require --manifest and clean their temp on failure.
    for script in ("sra_prefetch_runs.sh", "sra_fastq_sratools_runs.sh",
                   "sra_fastq_ftp_aspera_runs.sh"):
        body = (SCRIPTS / script).read_text(encoding="utf-8")
        assert "set -euo pipefail" in body, script
        assert "--manifest" in body, script
        assert "--manifest is required" in body, script
        assert "manifest_begin" in body and "manifest_finish" in body, script
        assert "trap manifest_cleanup EXIT" in body, script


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


if __name__ == "__main__":
    unittest.main()
