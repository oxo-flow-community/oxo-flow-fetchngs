#!/usr/bin/env python3
"""Executed offline branch tests for sra-tools conversion, fastq-dl and Aspera."""
import gzip
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import port_testlib as T  # noqa: E402
from test_branches_download import FASTERQ_STUB, PIGZ_STUB  # noqa: E402

FASTQDL_STUB = r'''
import json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'fastq-dl', 'argv': argv, 'cwd': os.getcwd()}) + '\n')
if os.environ.get('FASTQDL_FAIL') == '1':
    sys.exit(1)
opts = {}
i = 0
while i < len(argv):
    if argv[i].startswith('--') and i + 1 < len(argv) and not argv[i + 1].startswith('-'):
        opts[argv[i]] = argv[i + 1]; i += 2; continue
    i += 1
prefix = opts.get('--prefix', 'P')
run = opts.get('--accession', 'R')
outdir = opts.get('--outdir', '.')
empty = os.environ.get('FASTQDL_EMPTY', '')
os.makedirs(outdir, exist_ok=True)
if os.environ.get('FASTQDL_NO_FASTQ') != '1':
    for suffix in ('_1.fastq.gz', '_2.fastq.gz'):
        with open(os.path.join(outdir, run + suffix), 'wb') as fh:
            if empty not in ('fastq', 'all'):
                fh.write(('FQ:' + run + suffix + '\n').encode())
if os.environ.get('FASTQDL_NO_RUNINFO') != '1':
    with open(os.path.join(outdir, prefix + '-run-info.tsv'), 'w', encoding='utf-8') as fh:
        if empty not in ('runinfo', 'all'):
            fh.write('run\t%s\n' % run)
if os.environ.get('FASTQDL_MERGERS') == '1':
    with open(os.path.join(outdir, prefix + '-run-mergers.tsv'), 'w', encoding='utf-8') as fh:
        if empty not in ('mergers', 'all'):
            fh.write('merger\t%s\n' % run)
'''

ASCLI_STUB = r"""
import json, os, stat, sys, time
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({
        'tool': 'ascli', 'argv': argv,
        'env': {'GEM_HOME': os.environ.get('GEM_HOME'),
                'CONDA_PREFIX': os.environ.get('CONDA_PREFIX'),
                'HOME': os.environ.get('HOME')},
    }) + '\n')
if argv[:2] == ['conf', 'ascp'] and 'install' in argv:
    if os.environ.get('ASCLI_SLEEP'):
        time.sleep(float(os.environ['ASCLI_SLEEP']))
    sdk = os.path.join(os.environ['HOME'], '.aspera', 'sdk')
    os.makedirs(sdk, exist_ok=True)
    if os.environ.get('ASCLI_NO_ASCP') != '1':
        ascp_script = '''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'ascp', 'argv': argv}) + '\\n')
if os.environ.get('ASCP_FAIL') == '1':
    sys.exit(1)
url, out = argv[-2], argv[-1]
base = url.split('/')[-1]
with open(out, 'wb') as fh:
    if os.environ.get('ASCP_EMPTY') != '1':
        fh.write(('PAYLOAD:' + base + '\\n').encode())
'''
        path = os.path.join(sdk, 'ascp')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(ascp_script)
        os.chmod(path, 0o755)
    if os.environ.get('ASCLI_NO_BYPASS') != '1':
        with open(os.path.join(sdk, 'aspera_bypass_rsa.pem'), 'w', encoding='utf-8') as fh:
            fh.write('BYPASS')
sys.exit(0)
"""

FASTQ_BODY = b'@read\nACGT\n+\nIIII\n'


def rule_thread_override(text, rule, threads):
    """Return workflow text with one rule's [rules.resources] threads set."""
    marker = 'name = "%s"' % rule
    idx = text.index(marker)
    end = text.find("\n[[rules]]", idx)
    if end == -1:
        end = len(text)
    block = text[idx:end]
    old = "threads = 2"
    if old not in block:
        raise AssertionError("no threads = 2 in rule %s" % rule)
    return text[:idx] + block.replace(old, "threads = %d" % threads, 1) + text[end:]


def render_with_rule_threads(rule, threads, edits=(), replacements_after=()):
    """Render debug commands with config edits and a per-rule thread count."""
    text = T.MAIN_TEXT
    for old, new in edits:
        if old not in text:
            raise AssertionError("config edit target not found: %r" % old)
        text = text.replace(old, new)
    text = rule_thread_override(text, rule, threads)
    for old, new in replacements_after:
        if old not in text:
            raise AssertionError("mutation target not found: %r" % old)
        text = text.replace(old, new, 1)
    return T._debug_for_text(text)


class FasterqBranchTest(unittest.TestCase):
    def install_stubs(self, tmp):
        T.write_stub(tmp / "bin", "fasterq-dump", FASTERQ_STUB)
        T.write_stub(tmp / "bin", "pigz", PIGZ_STUB)

    def test_sratools_conversion_paired_single_sample_names_and_stale_cleanup(self):
        cmd = T.debug_commands(T.EDITS_SRATOOLS)["sra_fastq_sratools_sra_SRR9984183"]
        rows = [
            T.download_row(id="SRX1_SRR1", run_accession="SRR1", single_end="false"),
            T.download_row(id="SRX2_SRR2", run_accession="SRR2", single_end="true"),
        ]
        header = ["id", "run_accession", "single_end"]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            T.write_tsv(
                tmp / "results" / "ngs" / "metadata" / "sample_names.tsv",
                [{"run_accession": "SRR1", "sample_name": "CUSTOM1", "sample_label": "x"}],
                ["run_accession", "sample_name", "sample_label"],
            )
            for run in ("SRR1", "SRR2"):
                d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / run
                d.mkdir(parents=True, exist_ok=True)
                (d / (run + ".sra")).write_bytes(b"x")
            stale = tmp / ".fd_SRR9984183_SRR1"
            stale.mkdir()
            (stale / "stale.fastq").write_text("stale")
            result = T.run_rule(tmp, cmd, {"SINGLE_RUNS": "SRR2"})
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["CUSTOM1_1.fastq.gz", "CUSTOM1_2.fastq.gz", "SRX2_SRR2.fastq.gz"],
            )
            self.assertEqual(gzip.decompress((fastq / "CUSTOM1_1.fastq.gz").read_bytes()), FASTQ_BODY)
            self.assertEqual(gzip.decompress((fastq / "SRX2_SRR2.fastq.gz").read_bytes()), FASTQ_BODY)
            self.assertFalse((fastq / "CUSTOM1.fastq.gz").exists())
            self.assertEqual(list(tmp.glob(".fd_*")), [])
            calls = T.read_calls(tmp, "fasterq-dump")
            self.assertEqual(len(calls), 2)
            by_run = {c["argv"][-1].rsplit("/", 1)[-1]: c for c in calls}
            paired = by_run["SRR1"]
            for token in ("--split-files", "--include-technical", "--threads", "2",
                          "--outfile", "CUSTOM1.fastq"):
                self.assertIn(token, paired["argv"])
            self.assertTrue(os.path.isabs(paired["argv"][-1]))
            self.assertTrue(paired["argv"][-1].endswith("/results/ngs/sra/SRR9984183/SRR1"))
            self.assertTrue(os.path.realpath(paired["cwd"]).startswith(
                os.path.realpath(str(tmp)) + os.sep + ".fd_"))
            single = by_run["SRR2"]
            self.assertIn("SRX2_SRR2.fastq", single["argv"])
            self.assertNotIn("CUSTOM1", single["argv"])
            pigz_calls = T.read_calls(tmp, "pigz")
            self.assertEqual(len(pigz_calls), 2)
            for call in pigz_calls:
                self.assertEqual(call["argv"][call["argv"].index("--processes") + 1], "2")
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_sratools.tsv"
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(
                [line.split("\t") for line in manifest_rows[3:]],
                [
                    ["ngs/fastq/CUSTOM1_1.fastq.gz",
                     str((fastq / "CUSTOM1_1.fastq.gz").stat().st_size), "size"],
                    ["ngs/fastq/CUSTOM1_2.fastq.gz",
                     str((fastq / "CUSTOM1_2.fastq.gz").stat().st_size), "size"],
                    ["ngs/fastq/SRX2_SRR2.fastq.gz",
                     str((fastq / "SRX2_SRR2.fastq.gz").stat().st_size), "size"],
                ],
            )
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

    def test_fallback_filters_linked_rows_and_missing_prefetch_fails(self):
        cmd = T.debug_commands()["sra_fastq_sratools_fallback_sra_SRR9984183"]
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1", single_end="false",
                fastq_1="ftp://example/SRR1.fastq.gz",
            ),
            T.download_row(id="SRX2_SRR2", run_accession="SRR2", single_end="false"),
            T.download_row(
                id="SRX3_SRR3", run_accession="SRR3", single_end="true",
                fastq_aspera="fasp.example:/v/SRR3.fastq.gz",
            ),
        ]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR2"
            d.mkdir(parents=True, exist_ok=True)
            (d / "SRR2.sra").write_bytes(b"x")
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = T.read_calls(tmp, "fasterq-dump")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["argv"][-1].rsplit("/", 1)[-1], "SRR2")
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["SRX2_SRR2_1.fastq.gz", "SRX2_SRR2_2.fastq.gz"],
            )

        # Missing prefetch directory is a hard failure, not a silent skip,
        # and must remove a stale completion manifest.
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            rows_only = [T.download_row(id="SRX2_SRR2", run_accession="SRR2", single_end="false")]
            T.write_runinfo_owned(tmp, "SRR9984183", rows_only, T.DOWNLOAD_HEADER)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_sratools_fallback.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("prefetched SRA directory", result.stderr)
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

    def test_tool_threads_follow_rule_resources_and_mutation(self):
        # Upstream uses $task.cpus for fasterq-dump --threads, pigz
        # --processes and fastq-dl --cpus. The port must pass the rule's
        # configured threads ({threads}) instead of a hardcoded 2.
        rows_linkless = [
            T.download_row(id="SRX1_SRR1", run_accession="SRR1", single_end="false")
        ]

        def seed_prefetch(tmp):
            d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR1"
            d.mkdir(parents=True, exist_ok=True)
            (d / "SRR1.sra").write_bytes(b"x")

        cases = (
            ("sra_fastq_sratools", T.EDITS_SRATOOLS,
             "sra_fastq_sratools_sra_SRR9984183", None),
            ("sra_fastq_sratools_fallback", (),
             "sra_fastq_sratools_fallback_sra_SRR9984183", None),
            ("sra_fastq_sratools_dbgap", T.EDITS_DBGAP_NGC,
             "sra_fastq_sratools_dbgap_sra_SRR9984183", "dummy.ngc"),
        )
        for rule, edits, instance, cert in cases:
            with self.subTest(rule=rule), T.test_workdir() as tmp:
                self.install_stubs(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows_linkless, T.DOWNLOAD_HEADER)
                seed_prefetch(tmp)
                cmd = render_with_rule_threads(rule, 4, edits)[instance]
                if cert is not None:
                    cmd = cmd.replace('"***"', '"%s"' % cert)
                result = T.run_rule(tmp, cmd)
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = T.read_calls(tmp, "fasterq-dump")[0]["argv"]
                self.assertEqual(argv[argv.index("--threads") + 1], "4")
                pigz_argv = T.read_calls(tmp, "pigz")[0]["argv"]
                self.assertEqual(
                    pigz_argv[pigz_argv.index("--processes") + 1], "4")

        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "fastq-dl", FASTQDL_STUB)
            rows = [T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="ftp://example/SRR1.fastq.gz",
            )]
            header = ["id", "run_accession", "fastq_1", "fastq_aspera"]
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            cmd = render_with_rule_threads(
                "sra_fastq_fastqdl", 4, T.EDITS_FASTQDL_NOARGS
            )["sra_fastq_fastqdl_sra_SRR9984183"]
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = T.read_calls(tmp, "fastq-dl")[0]["argv"]
            self.assertEqual(argv[argv.index("--cpus") + 1], "4")

        # Mutation: reverting the inline fasterq-dump/pigz placeholders to
        # the old literal 2 must be caught (rule asks for 4 threads).
        cmd = render_with_rule_threads(
            "sra_fastq_sratools", 4, T.EDITS_SRATOOLS,
            replacements_after=[
                ("--threads {threads} --outfile", "--threads 2 --outfile"),
                ("pigz --no-name --processes {threads}", "pigz --no-name --processes 2"),
            ],
        )["sra_fastq_sratools_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows_linkless, T.DOWNLOAD_HEADER)
            seed_prefetch(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = T.read_calls(tmp, "fasterq-dump")[0]["argv"]
            self.assertEqual(argv[argv.index("--threads") + 1], "2")
            pigz_argv = T.read_calls(tmp, "pigz")[0]["argv"]
            self.assertEqual(pigz_argv[pigz_argv.index("--processes") + 1], "2")

        # Mutation: reverting the shared script to literal 2 must be caught
        # by the fallback rule test above (rule asks for 4 threads).
        script = (T.ROOT / "scripts" / "sra_fastq_sratools_runs.sh").read_text(
            encoding="utf-8")
        mutated = script.replace(
            '--threads "$threads"', "--threads 2", 1
        ).replace(
            '--processes "$threads"', "--processes 2", 1
        )
        self.assertNotEqual(mutated, script)
        base_cmd = T.debug_commands()["sra_fastq_sratools_fallback_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows_linkless, T.DOWNLOAD_HEADER)
            seed_prefetch(tmp)
            mut_script = tmp / "mutated_sra_fastq_sratools_runs.sh"
            mut_script.write_text(mutated, encoding="utf-8")
            cmd = render_with_rule_threads(
                "sra_fastq_sratools_fallback", 4
            )["sra_fastq_sratools_fallback_sra_SRR9984183"].replace(
                "scripts/sra_fastq_sratools_runs.sh", str(mut_script), 1)
            self.assertNotEqual(cmd, base_cmd)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = T.read_calls(tmp, "fasterq-dump")[0]["argv"]
            self.assertEqual(argv[argv.index("--threads") + 1], "2")
            pigz_argv = T.read_calls(tmp, "pigz")[0]["argv"]
            self.assertEqual(pigz_argv[pigz_argv.index("--processes") + 1], "2")

        # Mutation: reverting fastq-dl --cpus to literal 2 must be caught.
        cmd = render_with_rule_threads(
            "sra_fastq_fastqdl", 4, T.EDITS_FASTQDL_NOARGS,
            replacements_after=[("--cpus {threads}", "--cpus 2")],
        )["sra_fastq_fastqdl_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "fastq-dl", FASTQDL_STUB)
            rows = [T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="ftp://example/SRR1.fastq.gz",
            )]
            header = ["id", "run_accession", "fastq_1", "fastq_aspera"]
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = T.read_calls(tmp, "fastq-dl")[0]["argv"]
            self.assertEqual(argv[argv.index("--cpus") + 1], "2")

    def test_dbgap_certificate_reaches_fasterq_dump(self):
        rows = [T.download_row(id="SRX1_SRR1", run_accession="SRR1", single_end="false")]
        for edits, flag, value in (
            (T.EDITS_DBGAP_NGC, "--ngc", "dummy.ngc"),
            (T.EDITS_DBGAP_JWT, "--perm", "dummy.jwt"),
        ):
            cmd = T.debug_commands(edits)["sra_fastq_sratools_dbgap_sra_SRR9984183"]
            cmd = cmd.replace('"***"', '"%s"' % value)
            with T.test_workdir() as tmp:
                self.install_stubs(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
                d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR1"
                d.mkdir(parents=True, exist_ok=True)
                (d / "SRR1.sra").write_bytes(b"x")
                result = T.run_rule(tmp, cmd)
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = T.read_calls(tmp, "fasterq-dump")[0]["argv"]
                idx = argv.index(flag)
                self.assertEqual(argv[idx + 1], value)


    def test_sratools_rejects_empty_fastq_outputs_and_mutation(self):
        inline = T.debug_commands(T.EDITS_SRATOOLS)["sra_fastq_sratools_sra_SRR9984183"]
        fallback = T.debug_commands()["sra_fastq_sratools_fallback_sra_SRR9984183"]
        rows = [T.download_row(id="SRX1_SRR1", run_accession="SRR1", single_end="false")]
        for label, cmd, manifest_name in (
            ("inline", inline, "SRR9984183.sra_fastq_sratools.tsv"),
            ("fallback-script", fallback, "SRR9984183.sra_fastq_sratools_fallback.tsv"),
        ):
            with self.subTest(label=label), T.test_workdir() as tmp:
                self.install_stubs(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
                d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR1"
                d.mkdir(parents=True, exist_ok=True)
                (d / "SRR1.sra").write_bytes(b"x")
                manifest = tmp / "results" / "ngs" / "manifests" / manifest_name
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text("STALE\n", encoding="utf-8")
                result = T.run_rule(tmp, cmd, {"PIGZ_EMPTY": "1"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("produced an empty", result.stderr)
                self.assertFalse(manifest.exists(), "failed run left the old manifest")
                self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
                fastq = tmp / "results" / "ngs" / "fastq"
                self.assertEqual(list(fastq.glob("*.fastq.gz")), [])

        # Mutation: reverting the inline rule to the old `-f` loop moves the
        # zero-byte gzip into the published fastq directory before the
        # manifest helper rejects it; the no-output assertion above catches it.
        old_guard = (
            '            [ -s "$f" ] || { echo "ERROR: fasterq-dump/pigz produced an empty $base for $run" >&2; exit 1; }\n'
        )
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"', 'download_method = { default = "sratools"'),
            (old_guard, ""),
        ])["sra_fastq_sratools_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            d = tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR1"
            d.mkdir(parents=True, exist_ok=True)
            (d / "SRR1.sra").write_bytes(b"x")
            result = T.run_rule(tmp, mutated, {"PIGZ_EMPTY": "1"})
            self.assertNotEqual(result.returncode, 0)
            leaked = tmp / "results" / "ngs" / "fastq" / "SRX1_SRR1_1.fastq.gz"
            self.assertTrue(leaked.exists(), "old -f check did not move the empty file")
            self.assertEqual(leaked.stat().st_size, 0)


class FastqdlBranchTest(unittest.TestCase):
    def install_stub(self, tmp):
        T.write_stub(tmp / "bin", "fastq-dl", FASTQDL_STUB)

    def test_fastqdl_partitions_rows_extra_args_and_metadata_moves(self):
        cmd = T.debug_commands(T.EDITS_FASTQDL)["sra_fastq_fastqdl_sra_SRR9984183"]
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="ftp://example/SRR1.fastq.gz",
            ),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_aspera="fasp.example:/v/SRR2_1.fastq.gz;fasp.example:/v/SRR2_2.fastq.gz",
            ),
            T.download_row(id="SRX3_SRR3", run_accession="SRR3"),
            T.download_row(id="SRX4_SRR4", run_accession="", fastq_1="ftp://example/x.fastq.gz"),
        ]
        header = ["id", "run_accession", "fastq_1", "fastq_aspera"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = T.read_calls(tmp, "fastq-dl")
            self.assertEqual(len(calls), 2)
            by_run = {c["argv"][c["argv"].index("--accession") + 1]: c["argv"] for c in calls}
            self.assertEqual(sorted(by_run), ["SRR1", "SRR2"])
            for run, argv in by_run.items():
                self.assertIn("--protocol", argv)
                self.assertEqual(argv[argv.index("--protocol") + 1], "https")
                self.assertEqual(argv[argv.index("--cpus") + 1], "2")
                self.assertEqual(argv[argv.index("--outdir") + 1], ".")
            self.assertEqual(by_run["SRR1"][by_run["SRR1"].index("--prefix") + 1], "SRX1_SRR1")
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["SRR1_1.fastq.gz", "SRR1_2.fastq.gz", "SRR2_1.fastq.gz", "SRR2_2.fastq.gz"],
            )
            meta = tmp / "results" / "ngs" / "metadata"
            self.assertEqual(
                sorted(p.name for p in meta.glob("*-run-info.tsv")),
                ["SRX1_SRR1-run-info.tsv", "SRX2_SRR2-run-info.tsv"],
            )
            self.assertEqual((fastq / "SRR1_1.fastq.gz").read_bytes(), b"FQ:SRR1_1.fastq.gz\n")
            self.assertEqual(list(tmp.glob(".fdl_*")), [])
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_fastqdl.tsv"
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(
                [line.split("\t") for line in manifest_rows[3:]],
                [
                    ["ngs/fastq/SRR1_1.fastq.gz", "19", "size"],
                    ["ngs/fastq/SRR1_2.fastq.gz", "19", "size"],
                    ["ngs/metadata/SRX1_SRR1-run-info.tsv", "9", "size"],
                    ["ngs/fastq/SRR2_1.fastq.gz", "19", "size"],
                    ["ngs/fastq/SRR2_2.fastq.gz", "19", "size"],
                    ["ngs/metadata/SRX2_SRR2-run-info.tsv", "9", "size"],
                ],
            )
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

    def test_fastqdl_without_extra_args_optional_mergers_and_failure(self):
        cmd = T.debug_commands(T.EDITS_FASTQDL_NOARGS)["sra_fastq_fastqdl_sra_SRR9984183"]
        rows = [T.download_row(id="SRX1_SRR1", run_accession="SRR1", fastq_1="ftp://example/a.fastq.gz")]
        header = ["id", "run_accession", "fastq_1", "fastq_aspera"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            result = T.run_rule(tmp, cmd, {"FASTQDL_MERGERS": "1"})
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = T.read_calls(tmp, "fastq-dl")[0]["argv"]
            self.assertNotIn("--protocol", argv)
            meta = tmp / "results" / "ngs" / "metadata"
            self.assertTrue((meta / "SRX1_SRR1-run-info.tsv").is_file())
            self.assertTrue((meta / "SRX1_SRR1-run-mergers.tsv").is_file())
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_fastqdl.tsv"
            self.assertEqual(
                [line.split("\t")[0] for line in manifest.read_text().splitlines()[3:]],
                [
                    "ngs/fastq/SRR1_1.fastq.gz",
                    "ngs/fastq/SRR1_2.fastq.gz",
                    "ngs/metadata/SRX1_SRR1-run-info.tsv",
                    "ngs/metadata/SRX1_SRR1-run-mergers.tsv",
                ],
            )

        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            stale = tmp / ".fdl_SRR9984183_SRR1"
            stale.mkdir()
            (stale / "stale.fastq.gz").write_bytes(b"stale")
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_fastqdl.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd, {"FASTQDL_FAIL": "1"})
            self.assertNotEqual(result.returncode, 0)
            # Pre-clean removes stale files left by a previous failed attempt.
            self.assertFalse((stale / "stale.fastq.gz").exists())
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
            # A retry succeeds without leaking stale/temp files.
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["SRR1_1.fastq.gz", "SRR1_2.fastq.gz"],
            )
            self.assertFalse((fastq / "stale.fastq.gz").exists())
            self.assertEqual(list(tmp.glob(".fdl_*")), [])
            self.assertTrue(manifest.is_file())


    def test_fastqdl_rejects_empty_and_missing_outputs_and_mutation(self):
        cmd = T.debug_commands(T.EDITS_FASTQDL_NOARGS)["sra_fastq_fastqdl_sra_SRR9984183"]
        rows = [T.download_row(id="SRX1_SRR1", run_accession="SRR1", fastq_1="ftp://example/a.fastq.gz")]
        header = ["id", "run_accession", "fastq_1", "fastq_aspera"]
        scenarios = [
            ("empty_fastq", {"FASTQDL_EMPTY": "fastq"},
             "fastq-dl produced an empty SRR1_1.fastq.gz"),
            ("empty_runinfo", {"FASTQDL_EMPTY": "runinfo"},
             "fastq-dl produced an empty SRX1_SRR1-run-info.tsv"),
            ("empty_mergers", {"FASTQDL_EMPTY": "mergers", "FASTQDL_MERGERS": "1"},
             "fastq-dl produced an empty SRX1_SRR1-run-mergers.tsv"),
            ("missing_fastq", {"FASTQDL_NO_FASTQ": "1"},
             "fastq-dl produced no .fastq.gz files"),
            ("missing_runinfo", {"FASTQDL_NO_RUNINFO": "1"},
             "fastq-dl did not produce"),
        ]
        for label, env, expected in scenarios:
            with self.subTest(label=label), T.test_workdir() as tmp:
                self.install_stub(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
                manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_fastqdl.tsv"
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text("STALE\n", encoding="utf-8")
                result = T.run_rule(tmp, cmd, env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
                self.assertFalse(manifest.exists(), "failed run left the old manifest")
                self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
                fastq = tmp / "results" / "ngs" / "fastq"
                meta = tmp / "results" / "ngs" / "metadata"
                for path in list(fastq.glob("*.fastq.gz")) + list(meta.glob("*")):
                    self.assertGreater(path.stat().st_size, 0, "%s was published empty" % path)
                if label in ("empty_fastq", "missing_fastq"):
                    self.assertEqual(list(fastq.glob("*.fastq.gz")), [])
                if label in ("empty_runinfo", "missing_runinfo"):
                    self.assertFalse((meta / "SRX1_SRR1-run-info.tsv").exists())
                if label == "empty_mergers":
                    self.assertTrue((meta / "SRX1_SRR1-run-info.tsv").is_file())
                    self.assertFalse((meta / "SRX1_SRR1-run-mergers.tsv").exists())

        # Mutation: reverting the guards to the old `-f` checks moves the
        # zero-byte outputs into the published dirs before the manifest helper
        # rejects them; the non-empty-published-file assertions catch it.
        old_fastq_guard = (
            '            [ -s "$f" ] || { echo "ERROR: fastq-dl produced an empty $base for $run" >&2; exit 1; }\n'
        )
        old_runinfo_guard = (
            '        if [ ! -s "${run_id}-run-info.tsv" ]; then\n'
            '            echo "ERROR: fastq-dl produced an empty ${run_id}-run-info.tsv for $run" >&2\n'
            '            exit 1\n'
            '        fi\n'
        )
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"', 'download_method = { default = "fastq-dl"'),
            (old_fastq_guard, ""),
            (old_runinfo_guard, ""),
        ])["sra_fastq_fastqdl_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            result = T.run_rule(tmp, mutated, {"FASTQDL_EMPTY": "fastq"})
            self.assertNotEqual(result.returncode, 0)
            leaked = tmp / "results" / "ngs" / "fastq" / "SRR1_1.fastq.gz"
            self.assertTrue(leaked.exists(), "old -f check did not move the empty fastq")
            self.assertEqual(leaked.stat().st_size, 0)
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            result = T.run_rule(tmp, mutated, {"FASTQDL_EMPTY": "runinfo"})
            self.assertNotEqual(result.returncode, 0)
            leaked = tmp / "results" / "ngs" / "metadata" / "SRX1_SRR1-run-info.tsv"
            self.assertTrue(leaked.exists(), "old -f check did not move the empty run-info")
            self.assertEqual(leaked.stat().st_size, 0)


class AsperaBranchTest(unittest.TestCase):
    def install_stub(self, tmp):
        T.write_stub(tmp / "bin", "ascli", ASCLI_STUB)

    def test_aspera_cached_zero_byte_redownload_and_mutation(self):
        cmd = T.debug_commands(T.EDITS_ASPERA)["sra_fastq_aspera_sra_SRR9984183"]
        f1 = "fasp.example:/vol1/SRR1.fastq.gz"
        rows = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1", fastq_aspera=f1,
            md5_1=T.md5_hex(b""), single_end="true",
        )]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            fastq = tmp / "results" / "ngs" / "fastq"
            cached = fastq / "SRX1_SRR1.fastq.gz"
            cached.write_bytes(b"")
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(T.read_calls(tmp, "ascp")), 1)
            self.assertGreater(cached.stat().st_size, 0)
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        old_check = (
            '        if [ -s "$out" ] && printf \'%s  %s\\\\n\' "$expected" "$base" | '
            '(cd "$fastq_dir" && md5sum -c - > /dev/null 2>&1); then\n'
        )
        self.assertIn(old_check, T.MAIN_TEXT)
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"', 'download_method = { default = "aspera"'),
            (old_check, old_check.replace('if [ -s "$out" ]', 'if [ -f "$out" ]', 1)),
        ])["sra_fastq_aspera_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            fastq = tmp / "results" / "ngs" / "fastq"
            cached = fastq / "SRX1_SRR1.fastq.gz"
            cached.write_bytes(b"")
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, mutated)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file is empty", result.stderr)
            self.assertEqual(T.read_calls(tmp, "ascp"), [])
            self.assertEqual(cached.stat().st_size, 0)

    def test_aspera_empty_output_guard_and_mutation(self):
        cmd = T.debug_commands(T.EDITS_ASPERA)["sra_fastq_aspera_sra_SRR9984183"]
        f1 = "fasp.example:/vol1/SRR1.fastq.gz"
        rows = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1", fastq_aspera=f1,
            md5_1=T.md5_hex(b""), single_end="true",
        )]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            fastq = tmp / "results" / "ngs" / "fastq"
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd, {"ASCP_EMPTY": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ascp produced no/empty output", result.stderr)
            self.assertEqual(list(fastq.glob("*.fastq.gz")), [])
            self.assertEqual(list((fastq / "md5").glob("*.md5")), [])
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        guard = (
            '        [ -s "$out" ] || { echo "ERROR: ascp produced no/empty output for $base" >&2; '
            'rm -f "$out"; exit 1; }\n'
        )
        self.assertIn(guard, T.MAIN_TEXT)
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"', 'download_method = { default = "aspera"'),
            (guard, ""),
        ])["sra_fastq_aspera_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            fastq = tmp / "results" / "ngs" / "fastq"
            result = T.run_rule(tmp, mutated, {"ASCP_EMPTY": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file is empty", result.stderr)
            leaked = fastq / "SRX1_SRR1.fastq.gz"
            self.assertTrue(leaked.exists(), "old code did not publish the empty ascp output")
            self.assertEqual(leaked.stat().st_size, 0)
            self.assertEqual(len(list((fastq / "md5").glob("*.md5"))), 1)

    def test_aspera_paired_single_md5_rerun_and_errors(self):
        cmd = T.debug_commands(T.EDITS_ASPERA)["sra_fastq_aspera_sra_SRR9984183"]
        f1 = "fasp.example:/vol1/SRR1_1.fastq.gz"
        f2 = "fasp.example:/vol1/SRR1_2.fastq.gz"
        f3 = "fasp.example:/vol1/SRR2.fastq.gz"
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_aspera=f1 + ";" + f2,
                md5_1=T.md5_hex(T.payload_for(f1)),
                md5_2=T.md5_hex(T.payload_for(f2)), single_end="false",
            ),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2", fastq_aspera=f3,
                md5_1=T.md5_hex(T.payload_for(f3)), single_end="true",
            ),
            T.download_row(id="SRX3_SRR3", run_accession="SRR3", single_end="true"),
        ]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq = tmp / "results" / "ngs" / "fastq"
            expected = {
                "SRX1_SRR1_1.fastq.gz": T.payload_for(f1),
                "SRX1_SRR1_2.fastq.gz": T.payload_for(f2),
                "SRX2_SRR2.fastq.gz": T.payload_for(f3),
            }
            self.assertEqual(sorted(p.name for p in fastq.glob("*.fastq.gz")), sorted(expected))
            for name, payload in expected.items():
                self.assertEqual((fastq / name).read_bytes(), payload)
            self.assertEqual(len(list((fastq / "md5").glob("*.md5"))), 3)
            self.assertEqual(len(T.read_calls(tmp, "ascli")), 1)
            ascp = T.read_calls(tmp, "ascp")
            self.assertEqual(len(ascp), 3)
            argv = ascp[0]["argv"]
            for token in ("-QT", "-l", "300m", "-P33001", "-i"):
                self.assertIn(token, argv)
            self.assertTrue(argv[argv.index("-i") + 1].endswith("aspera_bypass_rsa.pem"))
            self.assertTrue(any(a.startswith("era-fasp@fasp.example:") for a in argv))
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(
                [line.split("\t") for line in manifest_rows[3:]],
                [
                    ["ngs/fastq/SRX1_SRR1_1.fastq.gz",
                     str(len(expected["SRX1_SRR1_1.fastq.gz"])),
                     "md5:" + T.md5_hex(T.payload_for(f1))],
                    ["ngs/fastq/SRX1_SRR1_2.fastq.gz",
                     str(len(expected["SRX1_SRR1_2.fastq.gz"])),
                     "md5:" + T.md5_hex(T.payload_for(f2))],
                    ["ngs/fastq/SRX2_SRR2.fastq.gz",
                     str(len(expected["SRX2_SRR2.fastq.gz"])),
                     "md5:" + T.md5_hex(T.payload_for(f3))],
                ],
            )
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

            # Rerun: SDK + valid md5 outputs mean no ascli/ascp call; the
            # manifest is rewritten identically.
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(T.read_calls(tmp, "ascli"), [])
            self.assertEqual(T.read_calls(tmp, "ascp"), [])
            self.assertEqual(manifest.read_text().splitlines(), manifest_rows)

            # Corrupt one output: exactly one ascp re-download repairs it.
            (fastq / "SRX1_SRR1_2.fastq.gz").write_bytes(b"bad")
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(T.read_calls(tmp, "ascp")), 1)
            self.assertEqual((fastq / "SRX1_SRR1_2.fastq.gz").read_bytes(), expected["SRX1_SRR1_2.fastq.gz"])
            self.assertEqual(manifest.read_text().splitlines(), manifest_rows)

        # Error branches: missing SDK binary, missing bypass key and md5
        # mismatch fail closed and remove a stale completion manifest.
        for env_flag, needle in (
            ("ASCLI_NO_ASCP", "ascp not found"),
            ("ASCLI_NO_BYPASS", "Bypass key not found"),
        ):
            with T.test_workdir() as tmp:
                self.install_stub(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
                manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text("STALE\n", encoding="utf-8")
                result = T.run_rule(tmp, cmd, {env_flag: "1"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(needle, result.stderr)
                self.assertFalse(manifest.exists())
                self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
        bad = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1", fastq_aspera=f3,
            md5_1="0" * 32, single_end="true",
        )]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", bad, T.DOWNLOAD_HEADER)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_aspera.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("FAILED", result.stdout + result.stderr)
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

    def gem_home_for(self, cmd, env_extra):
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            T.write_runinfo_owned(tmp, "SRR9984183", [], T.DOWNLOAD_HEADER)
            result = T.run_rule(tmp, cmd, env_extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = T.read_calls(tmp, "ascli")
            self.assertEqual(len(calls), 1)
            return calls[0]["env"]["GEM_HOME"]

    def test_aspera_gem_home_preserved_prefix_fallback_and_mutation(self):
        cmd = T.debug_commands(T.EDITS_ASPERA)["sra_fastq_aspera_sra_SRR9984183"]
        prefix = "/tmp/fake-conda-prefix"
        # (a) A preset GEM_HOME (conda activation) is preserved.
        self.assertEqual(
            self.gem_home_for(cmd, {"GEM_HOME": "/tmp/preset-gems", "CONDA_PREFIX": prefix}),
            "/tmp/preset-gems",
        )
        # (b) Unset GEM_HOME resolves to $CONDA_PREFIX/share/rubygems.
        self.assertEqual(
            self.gem_home_for(cmd, {"GEM_HOME": None, "CONDA_PREFIX": prefix}),
            prefix + "/share/rubygems",
        )
        # (c) Without a conda prefix, keep the upstream image fallback path.
        self.assertEqual(
            self.gem_home_for(cmd, {"GEM_HOME": None, "CONDA_PREFIX": None}),
            "/usr/local/share/rubygems",
        )
        # Mutation self-test: reverting to the upstream-only export breaks (b).
        old_block = (
            'if [ -z "${GEM_HOME:-}" ]; then\n'
            '    export GEM_HOME="${CONDA_PREFIX:-/usr/local}/share/rubygems"\n'
            'fi'
        )
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"',
             'download_method = { default = "aspera"'),
            (old_block, 'export GEM_HOME="${GEM_HOME:-/usr/local/share/rubygems}"'),
        ])
        mutated_cmd = mutated["sra_fastq_aspera_sra_SRR9984183"]
        mutated_home = self.gem_home_for(
            mutated_cmd, {"GEM_HOME": None, "CONDA_PREFIX": prefix}
        )
        self.assertEqual(mutated_home, "/usr/local/share/rubygems")
        with self.assertRaises(AssertionError):
            self.assertEqual(mutated_home, prefix + "/share/rubygems")

    def test_aspera_sdk_bootstrap_concurrent_lock_and_mutation(self):
        cmd = T.debug_commands(T.EDITS_ASPERA)["sra_fastq_aspera_sra_SRR9984183"]
        new_block = '''if [ ! -d "${HOME}/.aspera/sdk" ]; then
    mkdir -p "${HOME}/.aspera"
    sdk_lock="${HOME}/.aspera/.ascp-install.lock"
    waits=0
    while [ ! -d "${HOME}/.aspera/sdk" ]; do
        if mkdir "$sdk_lock" 2>/dev/null; then
            trap 'rm -rf "$sdk_lock"' EXIT
            if [ ! -d "${HOME}/.aspera/sdk" ]; then
                ascli conf ascp install 1>&2
            fi
            rm -rf "$sdk_lock"
            trap - EXIT
            break
        fi
        waits=$((waits + 1))
        [ "$waits" -lt 600 ] || { echo "ERROR: timed out waiting for concurrent ascp SDK install" >&2; exit 1; }
        sleep 1
    done
fi'''
        old_block = '''if [ ! -d "${HOME}/.aspera/sdk" ]; then
    ascli conf ascp install 1>&2
fi'''
        mutated = T.debug_commands_mutated([
            ('download_method = { default = "ftp"',
             'download_method = { default = "aspera"'),
            (new_block, old_block),
        ])["sra_fastq_aspera_sra_SRR9984183"]

        for label, command, expected in (
            ("production", cmd, 1), ("old_lockless_mutation", mutated, 2),
        ):
            with self.subTest(label=label), T.test_workdir() as tmp:
                self.install_stub(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", [], T.DOWNLOAD_HEADER)
                env = T.rule_env(tmp, {"ASCLI_SLEEP": "2"})
                first = subprocess.Popen(
                    ["bash", "-c", command], cwd=tmp, env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                # Wait until the first instance has entered ascli (it holds
                # the lock and is still sleeping); then launch the contender.
                deadline = time.time() + 15
                while time.time() < deadline:
                    if any(call["tool"] == "ascli" for call in T.read_calls(tmp, "ascli")):
                        break
                    time.sleep(0.05)
                else:
                    first.kill()
                    self.fail("first Aspera instance never started SDK bootstrap")
                self.assertFalse(
                    (tmp / "home" / ".aspera" / "sdk").exists(),
                    "ascli stub should still be sleeping before creating the SDK",
                )
                second = subprocess.Popen(
                    ["bash", "-c", command], cwd=tmp, env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                for proc in (first, second):
                    out, err = proc.communicate(timeout=30)
                    self.assertEqual(proc.returncode, 0, err)
                calls = T.read_calls(tmp, "ascli")
                self.assertEqual(
                    {call["env"]["HOME"] for call in calls},
                    {str(tmp / "home")},
                    calls,
                )
                if label == "production":
                    self.assertEqual(len(calls), 1, calls)
                    self.assertTrue((tmp / "home" / ".aspera" / "sdk" / "ascp").is_file())
                    self.assertTrue(
                        (tmp / "home" / ".aspera" / "sdk" / "aspera_bypass_rsa.pem").is_file()
                    )
                else:
                    self.assertGreaterEqual(len(calls), expected, calls)


if __name__ == "__main__":
    unittest.main()
