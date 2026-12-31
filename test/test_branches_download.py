#!/usr/bin/env python3
"""Executed offline branch tests for the download rules.

The real expanded rule shells (from `oxo-flow debug`) run against
deterministic fixtures with stubbed network tools; assertions check numeric
content, file names, argument vectors, rerun/idempotency and failure
branches. No network or conda environment is used.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import port_testlib as T  # noqa: E402

WGET_STUB = r'''
import json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'wget', 'argv': argv}) + '\n')
if os.environ.get('WGET_FAIL') == '1':
    sys.exit(1)
out = url = None
i = 0
while i < len(argv):
    a = argv[i]
    if a == '-O':
        out = argv[i + 1]; i += 2; continue
    if a in ('-t', '-w', '-T'):
        i += 2; continue
    if a.startswith('-'):
        i += 1; continue
    url = a; i += 1
if out and url:
    base = url.rstrip('/').split('/')[-1]
    mode = 'ab' if ('-c' in argv and os.path.exists(out)) else 'wb'
    with open(out, mode) as fh:
        fh.write(('PAYLOAD:' + base + '\n').encode())
'''

PREFETCH_STUB = r'''
import json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'prefetch', 'argv': argv, 'cwd': os.getcwd()}) + '\n')
if os.environ.get('PREFETCH_FAIL') == '1':
    sys.exit(1)
run = argv[-1]
os.makedirs(run, exist_ok=True)
with open(os.path.join(run, run + '.sra'), 'wb') as fh:
    fh.write(b'SRA-DATA')
'''

VDB_VALIDATE_STUB = r'''
import json, os, sys
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'vdb-validate', 'argv': sys.argv[1:]}) + '\n')
if os.environ.get('VDB_VALIDATE_FAIL') == '1':
    sys.exit(1)
print(os.environ.get('VDB_OUTPUT', 'checksums missing'))
'''

CURL_STUB = r'''
import json, os, sys
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'curl', 'argv': sys.argv[1:]}) + '\n')
print(os.environ.get('VALID_MD5', '0' * 32))
'''

VDB_CONFIG_STUB = r'''
import json, os, sys
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'vdb-config', 'argv': sys.argv[1:]}) + '\n')
sys.exit(1)
'''

SLEEP_STUB = r'''
import json, os, sys
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'sleep', 'argv': sys.argv[1:]}) + '\n')
sys.exit(0)
'''

FASTERQ_STUB = r'''
import json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'fasterq-dump', 'argv': argv, 'cwd': os.getcwd()}) + '\n')
out = None
for i, a in enumerate(argv):
    if a == '--outfile':
        out = argv[i + 1]
sra = argv[-1]
run = os.path.basename(sra.rstrip('/'))
prefix = out[:-len('.fastq')] if out.endswith('.fastq') else out
data = b'@read\nACGT\n+\nIIII\n'
with open(out, 'wb') as fh:
    fh.write(data)
if run not in os.environ.get('SINGLE_RUNS', '').split(','):
    for suffix in ('_1.fastq', '_2.fastq'):
        with open(prefix + suffix, 'wb') as fh:
            fh.write(data)
'''

PIGZ_STUB = r'''
import gzip, json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'pigz', 'argv': argv}) + '\n')
if os.environ.get('PIGZ_EMPTY') == '1':
    for a in argv:
        if a.startswith('-') or a.isdigit() or not os.path.isfile(a):
            continue
        open(a + '.gz', 'wb').close()
        os.remove(a)
    sys.exit(0)
for a in argv:
    if a.startswith('-') or a.isdigit() or not os.path.isfile(a):
        continue
    with open(a, 'rb') as fh:
        data = fh.read()
    with open(a + '.gz', 'wb') as fh:
        fh.write(gzip.compress(data, mtime=0))
    os.remove(a)
'''


class FtpBranchTest(unittest.TestCase):
    def write_fixture(self, tmp, rows, sample="SRR9984183"):
        header = ["id", "run_accession", "fastq_1", "fastq_2", "md5_1", "md5_2", "single_end"]
        T.write_runinfo_owned(tmp, sample, rows, header)

    def test_corrupt_repair_mutation_old_direct_wget_fails(self):
        # Mutation self-test: restoring the old direct `-c -O "$out"` fetch
        # on an existing corrupt file appends to it under an append-aware
        # wget, so the md5 check fails forever. The new staged path repairs it.
        start = T.MAIN_TEXT.index('        rm -f "$out"\n        stage_dir=')
        end_marker = '        cleanup_fetch\n'
        end = T.MAIN_TEXT.index(end_marker, start) + len(end_marker)
        new_block = T.MAIN_TEXT[start:end]
        old_block = (
            '        wget -t 5 -nv -w 5 --random-wait -c -T 60 -O "$out" "$url" || exit 1\n'
            '        printf \'%s  %s\\\\n\' "$expected" "$base" > "$md5_dir/${base}.md5"\n'
            '        (cd "$fastq_dir" && md5sum -c "md5/${base}.md5") || exit 1\n'
        )
        mutated = T.debug_commands_mutated([(new_block, old_block)])[
            "sra_fastq_ftp_sra_SRR9984183"
        ]
        url = "ftp://example/SRR1.fastq.gz"
        rows = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1", fastq_1=url,
            md5_1=T.md5_hex(T.payload_for(url)), single_end="true",
        )]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            self.write_fixture(tmp, rows)
            fastq = tmp / "results" / "ngs" / "fastq"
            (fastq / "SRX1_SRR1.fastq.gz").write_bytes(b"CORRUPT")
            result = T.run_rule(tmp, mutated)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("FAILED", result.stdout + result.stderr)
            self.assertNotEqual(
                (fastq / "SRX1_SRR1.fastq.gz").read_bytes(),
                T.payload_for(url),
            )

            result = T.run_rule(
                tmp, T.debug_commands()["sra_fastq_ftp_sra_SRR9984183"]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (fastq / "SRX1_SRR1.fastq.gz").read_bytes(),
                T.payload_for(url),
            )

    def test_ftp_download_verify_rerun_and_failure(self):
        cmds = T.debug_commands()
        cmd = cmds["sra_fastq_ftp_sra_SRR9984183"]
        self.assertIn("wget -t 5 -nv -w 5 --random-wait -c -T 60", cmd)
        url1, url2 = "ftp://example/SRR1_1.fastq.gz", "ftp://example/SRR1_2.fastq.gz"
        url3 = "ftp://example/SRR2.fastq.gz"
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1=url1, fastq_2=url2,
                md5_1=T.md5_hex(T.payload_for(url1)),
                md5_2=T.md5_hex(T.payload_for(url2)), single_end="false",
            ),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1=url3, md5_1=T.md5_hex(T.payload_for(url3)), single_end="true",
            ),
            T.download_row(id="SRX3_SRR3", run_accession="SRR3", single_end="false"),
        ]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            self.write_fixture(tmp, rows)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq = tmp / "results" / "ngs" / "fastq"
            expected = {
                "SRX1_SRR1_1.fastq.gz": T.payload_for(url1),
                "SRX1_SRR1_2.fastq.gz": T.payload_for(url2),
                "SRX2_SRR2.fastq.gz": T.payload_for(url3),
            }
            self.assertEqual(sorted(p.name for p in fastq.glob("*.fastq.gz")), sorted(expected))
            for name, payload in expected.items():
                self.assertEqual((fastq / name).read_bytes(), payload)
            md5_files = sorted(p.name for p in (fastq / "md5").glob("*.md5"))
            self.assertEqual(len(md5_files), 3)
            calls = T.read_calls(tmp, "wget")
            self.assertEqual(len(calls), 3)
            self.assertTrue(any("SRR3" in line for line in result.stderr.splitlines())
                            or "no FTP link" in result.stderr)

            # Declared completion manifest: one row per verified file with
            # exact byte size and the verified ENA md5; no temp debris.
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_ftp.tsv"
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
                     "md5:" + T.md5_hex(T.payload_for(url1))],
                    ["ngs/fastq/SRX1_SRR1_2.fastq.gz",
                     str(len(expected["SRX1_SRR1_2.fastq.gz"])),
                     "md5:" + T.md5_hex(T.payload_for(url2))],
                    ["ngs/fastq/SRX2_SRR2.fastq.gz",
                     str(len(expected["SRX2_SRR2.fastq.gz"])),
                     "md5:" + T.md5_hex(T.payload_for(url3))],
                ],
            )
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

            # Rerun with valid files: no wget call (verified md5 reuse) and
            # the manifest is rewritten identically.
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(T.read_calls(tmp, "wget"), [])
            self.assertEqual(manifest.read_text().splitlines(), manifest_rows)

            # Corrupt one file: only that file is re-downloaded and repaired.
            (fastq / "SRX1_SRR1_1.fastq.gz").write_bytes(b"corrupt")
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = T.read_calls(tmp, "wget")
            self.assertEqual(len(calls), 1)
            self.assertEqual((fastq / "SRX1_SRR1_1.fastq.gz").read_bytes(), expected["SRX1_SRR1_1.fastq.gz"])
            self.assertEqual(list(fastq.glob(".fetch_*")), [])
            self.assertEqual(manifest.read_text().splitlines(), manifest_rows)

        # Failure branch: md5 mismatch fails the rule (no fake green) and
        # removes a stale completion manifest and temp file.
        bad = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1", fastq_1=url1,
                md5_1="0" * 32, single_end="true",
            )
        ]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            self.write_fixture(tmp, bad)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_ftp.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("FAILED", result.stdout + result.stderr)
            self.assertFalse(manifest.exists(), "failed rule left a stale manifest")
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        # Failure branch: wget exit status propagates (fail-closed).
        good = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1", fastq_1=url1,
                md5_1=T.md5_hex(T.payload_for(url1)), single_end="true",
            )
        ]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            self.write_fixture(tmp, good)
            result = T.run_rule(tmp, cmd, {"WGET_FAIL": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((tmp / "results" / "ngs" / "fastq" / "SRX1_SRR1.fastq.gz").exists())

    def test_ftp_linkless_rows_write_header_only_manifest(self):
        cmd = T.debug_commands()["sra_fastq_ftp_sra_SRR9984183"]
        rows = [T.download_row(id="SRX3_SRR3", run_accession="SRR3", single_end="true")]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            self.write_fixture(tmp, rows)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_fastq_ftp.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(manifest.read_text().splitlines(), [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            # A link-less row is skipped; the manifest still records that the
            # rule completed (header only), clearing the stale sentinel.
            self.assertEqual(T.read_calls(tmp, "wget"), [])

    def test_ftp_fasp_only_row_fails_loudly_and_mutation(self):
        # Upstream's `branch` closure sends a run with a fasp link
        # (fastq_aspera) but no FTP link (fastq_1) to the FTP arm under
        # download_method = 'ftp' and passes an empty fastq_1 to
        # SRA_FASTQ_FTP, which fails on the missing URL. The per-run
        # sra-tools fallback only takes runs with neither link. The port
        # must fail loudly instead of skipping the row with a warning while
        # the samplesheet points at nonexistent local FastQs.
        cmd = T.debug_commands()["sra_fastq_ftp_sra_SRR9984183"]
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="ftp://example/SRR1.fastq.gz",
                md5_1=T.md5_hex(T.payload_for("ftp://example/SRR1.fastq.gz")),
                single_end="true",
            ),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1="",
                fastq_aspera="fasp.example:/v/SRR2_1.fastq.gz;fasp.example:/v/SRR2_2.fastq.gz",
                single_end="false",
            ),
        ]
        for label, edits in (("fallback-on", ()), ("fallback-off", T.EDITS_NOFALLBACK)):
            with self.subTest(label=label), T.test_workdir() as tmp:
                T.write_stub(tmp / "bin", "wget", WGET_STUB)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
                manifest = (tmp / "results" / "ngs" / "manifests" /
                            "SRR9984183.sra_fastq_ftp.tsv")
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text("STALE\n", encoding="utf-8")
                result = T.run_rule(
                    tmp, T.debug_commands(edits)["sra_fastq_ftp_sra_SRR9984183"])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SRR2 has no FTP link (fastq_1)", result.stderr)
                self.assertIn("fastq_aspera", result.stderr)
                self.assertIn("download_method = 'aspera'", result.stderr)
                # Fail before any download; no partial state or stale manifest.
                self.assertEqual(T.read_calls(tmp, "wget"), [])
                self.assertFalse(manifest.exists())
                self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
                fastq = tmp / "results" / "ngs" / "fastq"
                self.assertEqual(list(fastq.glob("*.fastq.gz")), [])

        # Mutation self-test: removing the pre-scan guard restores the old
        # silent-skip behavior (exit 0, warning, no FastQs, header-only
        # manifest), so the test above catches the defect.
        start = T.MAIN_TEXT.index(
            "# Upstream's `branch` closure classifies a run with a fasp link")
        end = T.MAIN_TEXT.index(
            "# One row per run: download each FastQ file", start)
        guard = T.MAIN_TEXT[start:end]
        self.assertIn("has no FTP link (fastq_1) but has a fasp link", guard)
        mutated = T.debug_commands_mutated([(guard, "")])[
            "sra_fastq_ftp_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            result = T.run_rule(tmp, mutated)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no FTP/fasp link for SRX2_SRR2", result.stderr)
            self.assertNotIn("fastq_aspera", result.stderr)
            manifest = (tmp / "results" / "ngs" / "manifests" /
                        "SRR9984183.sra_fastq_ftp.tsv")
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(len(manifest_rows), 4)
            self.assertTrue(
                manifest_rows[3].startswith("ngs/fastq/SRX1_SRR1.fastq.gz\t"))
            self.assertNotIn("SRR2", manifest.read_text())
            # Only the valid FTP row downloaded; SRR2 silently absent.
            self.assertEqual(len(T.read_calls(tmp, "wget")), 1)
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["SRX1_SRR1.fastq.gz"],
            )

    def test_ftp_aspera_fallback_partitions_rows_and_uses_sample_names(self):
        cmds = T.debug_commands(T.EDITS_ASPERA)
        cmd = cmds["sra_fastq_ftp_aspera_fallback_sra_SRR9984183"]
        url1, url2 = "ftp://example/SRR2_1.fastq.gz", "ftp://example/SRR2_2.fastq.gz"
        rows = [
            T.download_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="ftp://example/SRR1_1.fastq.gz",
                fastq_aspera="fasp.example:/v/SRR1_1.fastq.gz;fasp.example:/v/SRR1_2.fastq.gz",
                single_end="false",
            ),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1=url1, fastq_2=url2,
                md5_1=T.md5_hex(T.payload_for(url1)),
                md5_2=T.md5_hex(T.payload_for(url2)),
                single_end="false",
            ),
            T.download_row(
                id="SRX3_SRR3", run_accession="SRR3",
                fastq_1="", fastq_aspera="", single_end="true",
            ),
        ]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_tsv(
                tmp / "results" / "ngs" / "metadata" / "sample_names.tsv",
                [{"run_accession": "SRR2", "sample_name": "CUSTOM2", "sample_label": "liver"}],
                ["run_accession", "sample_name", "sample_label"],
            )
            T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq = tmp / "results" / "ngs" / "fastq"
            self.assertEqual(
                sorted(p.name for p in fastq.glob("*.fastq.gz")),
                ["CUSTOM2_1.fastq.gz", "CUSTOM2_2.fastq.gz"],
            )
            self.assertEqual(len(T.read_calls(tmp, "wget")), 2)
            self.assertEqual((fastq / "CUSTOM2_1.fastq.gz").read_bytes(), T.payload_for(url1))
            manifest = (tmp / "results" / "ngs" / "manifests" /
                        "SRR9984183.sra_fastq_ftp_aspera_fallback.tsv")
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(
                [line.split("\t") for line in manifest_rows[3:]],
                [
                    ["ngs/fastq/CUSTOM2_1.fastq.gz", str(len(T.payload_for(url1))),
                     "md5:" + T.md5_hex(T.payload_for(url1))],
                    ["ngs/fastq/CUSTOM2_2.fastq.gz", str(len(T.payload_for(url2))),
                     "md5:" + T.md5_hex(T.payload_for(url2))],
                ],
            )

            # Corrupt fallback file repair must also stage in a fresh temp
            # path (append-aware wget stub exposes the old -c -O hazard).
            (fastq / "CUSTOM2_1.fastq.gz").write_bytes(b"CORRUPT")
            T.clear_calls(tmp)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(T.read_calls(tmp, "wget")), 1)
            self.assertEqual((fastq / "CUSTOM2_1.fastq.gz").read_bytes(), T.payload_for(url1))
            self.assertEqual(list(fastq.glob(".fetch_*")), [])
            self.assertEqual(manifest.read_text().splitlines(), manifest_rows)


    def test_zero_byte_cached_redownload_ftp_inline_and_fallback_and_mutations(self):
        empty_md5 = T.md5_hex(b"")
        url = "ftp://example/SRR1.fastq.gz"
        rows = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1", fastq_1=url,
            md5_1=empty_md5, single_end="true",
        )]
        header = ["id", "run_accession", "fastq_1", "fastq_2", "md5_1", "md5_2", "single_end"]

        def seed(tmp, manifest_name, names):
            fastq = tmp / "results" / "ngs" / "fastq"
            for name in names:
                (fastq / name).write_bytes(b"")
            manifest = tmp / "results" / "ngs" / "manifests" / manifest_name
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            return fastq, manifest

        # Inline FTP rule: a zero-byte cache whose md5 matches the empty-file
        # md5 must not be reused; wget is invoked and the rule fails closed.
        ftp_cmd = T.debug_commands()["sra_fastq_ftp_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            fastq, manifest = seed(tmp, "SRR9984183.sra_fastq_ftp.tsv",
                                   ["SRX1_SRR1.fastq.gz"])
            result = T.run_rule(tmp, ftp_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(T.read_calls(tmp, "wget")), 1)
            self.assertFalse((fastq / "SRX1_SRR1.fastq.gz").exists())
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        ftp_old = (
            '        if [ -s "$out" ] && printf \'%s  %s\\n\' "$expected" "$base" | '
            '(cd "$fastq_dir" && md5sum -c - > /dev/null 2>&1); then\n'
        )
        self.assertIn(ftp_old, T.MAIN_TEXT)
        mutated_ftp = T.debug_commands_mutated([(
            ftp_old, ftp_old.replace('if [ -s "$out" ]', 'if [ -f "$out" ]', 1)
        )])["sra_fastq_ftp_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_runinfo_owned(tmp, "SRR9984183", rows, header)
            fastq, manifest = seed(tmp, "SRR9984183.sra_fastq_ftp.tsv",
                                   ["SRX1_SRR1.fastq.gz"])
            result = T.run_rule(tmp, mutated_ftp)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file is empty", result.stderr)
            self.assertEqual(T.read_calls(tmp, "wget"), [])
            self.assertEqual((fastq / "SRX1_SRR1.fastq.gz").stat().st_size, 0)

        # FTP fallback helper script (download_method=aspera, FTP arm).
        fallback_cmd = T.debug_commands(T.EDITS_ASPERA)[
            "sra_fastq_ftp_aspera_fallback_sra_SRR9984183"]
        url1, url2 = "ftp://example/SRR1_1.fastq.gz", "ftp://example/SRR1_2.fastq.gz"
        fb_rows = [T.download_row(
            id="SRX1_SRR1", run_accession="SRR1",
            fastq_1=url1, fastq_2=url2,
            md5_1=empty_md5, md5_2=empty_md5, single_end="false",
        )]
        fb_names = ["SRX1_SRR1_1.fastq.gz", "SRX1_SRR1_2.fastq.gz"]
        script_path = T.ROOT / "scripts" / "sra_fastq_ftp_aspera_runs.sh"
        script_text = script_path.read_text(encoding="utf-8")
        script_old = (
            '        if [ -s "$out" ] && printf \'%s  %s\\n\' "$expected" "$base" | '
            '(cd "$fastq_dir" && md5sum -c - > /dev/null 2>&1); then\n'
        )
        self.assertIn(script_old, script_text)
        mutated_script_text = script_text.replace(
            script_old,
            script_old.replace('if [ -s "$out" ]', 'if [ -f "$out" ]', 1),
            1,
        )

        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_runinfo_owned(tmp, "SRR9984183", fb_rows, header)
            fastq, manifest = seed(
                tmp, "SRR9984183.sra_fastq_ftp_aspera_fallback.tsv", fb_names)
            result = T.run_rule(tmp, fallback_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(len(T.read_calls(tmp, "wget")), 1)
            self.assertFalse((fastq / "SRX1_SRR1_1.fastq.gz").exists())
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        with T.test_workdir() as tmp:
            T.write_stub(tmp / "bin", "wget", WGET_STUB)
            T.write_runinfo_owned(tmp, "SRR9984183", fb_rows, header)
            fastq, manifest = seed(
                tmp, "SRR9984183.sra_fastq_ftp_aspera_fallback.tsv", fb_names)
            mut_script = tmp / "mutated_sra_fastq_ftp_aspera_runs.sh"
            mut_script.write_text(mutated_script_text, encoding="utf-8")
            mutated_cmd = fallback_cmd.replace(
                "scripts/sra_fastq_ftp_aspera_runs.sh", str(mut_script), 1)
            self.assertNotEqual(mutated_cmd, fallback_cmd)
            result = T.run_rule(tmp, mutated_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest file is empty", result.stderr)
            self.assertEqual(T.read_calls(tmp, "wget"), [])
            self.assertEqual((fastq / "SRX1_SRR1_1.fastq.gz").stat().st_size, 0)


class PrefetchBranchTest(unittest.TestCase):
    def install_stubs(self, tmp):
        for name, body in (
            ("prefetch", PREFETCH_STUB), ("vdb-validate", VDB_VALIDATE_STUB),
            ("curl", CURL_STUB), ("vdb-config", VDB_CONFIG_STUB), ("sleep", SLEEP_STUB),
        ):
            T.write_stub(tmp / "bin", name, body)

    def write_rows(self, tmp, with_fasp=False):
        rows = [
            T.download_row(id="SRX1_SRR1", run_accession="SRR1", fastq_1="", fastq_aspera=""),
            T.download_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1="ftp://example/SRR2.fastq.gz", single_end="true",
            ),
        ]
        if with_fasp:
            # fasp-only row: upstream's branch keeps it on the FTP arm under
            # download_method = 'ftp'; the per-run sra-tools fallback (and
            # its prefetch filter) must not take it.
            rows.append(T.download_row(
                id="SRX3_SRR3", run_accession="SRR3",
                fastq_1="", fastq_aspera="fasp.example:/v/SRR3.fastq.gz",
                single_end="true",
            ))
        header = ["id", "run_accession", "fastq_1", "fastq_2", "fastq_aspera", "single_end"]
        T.write_runinfo_owned(tmp, "SRR9984183", rows, header)

    def test_sratools_prefetch_all_rows_and_validate(self):
        cmds = T.debug_commands(T.EDITS_SRATOOLS)
        cmd = cmds["sra_prefetch_sra_SRR9984183"]
        valid = T.md5_hex(b"SRA-DATA")
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            self.write_rows(tmp)
            result = T.run_rule(tmp, cmd, {"VALID_MD5": valid})
            self.assertEqual(result.returncode, 0, result.stderr)
            prefetch = T.read_calls(tmp, "prefetch")
            self.assertEqual(len(prefetch), 2)
            self.assertEqual(sorted(c["argv"][-1] for c in prefetch), ["SRR1", "SRR2"])
            self.assertEqual(len(T.read_calls(tmp, "vdb-validate")), 2)
            self.assertEqual(len(T.read_calls(tmp, "curl")), 2)
            self.assertTrue((tmp / "results" / "ngs" / "sra" / "SRR9984183" / "SRR1" / "SRR1.sra").is_file())
            settings = tmp / "results" / "ngs" / "custom" / "user-settings.mkfg"
            self.assertTrue(settings.is_file())
            content = settings.read_text()
            self.assertIn('/LIBS/GUID = "', content)
            self.assertIn('report_instance_identity = "true"', content)
            self.assertIn("5 1 100", result.stdout)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_prefetch.tsv"
            self.assertEqual(manifest.read_text().splitlines(), [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
                "ngs/sra/SRR9984183/SRR1\t-\tvdb-validate+md5",
                "ngs/sra/SRR9984183/SRR2\t-\tvdb-validate+md5",
            ])

    def test_fallback_prefetch_filters_linked_rows_and_reports_md5_mismatch(self):
        cmds = T.debug_commands()
        cmd = cmds["sra_prefetch_fallback_sra_SRR9984183"]
        valid = T.md5_hex(b"SRA-DATA")
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            self.write_rows(tmp, with_fasp=True)
            result = T.run_rule(tmp, cmd, {"VALID_MD5": valid})
            self.assertEqual(result.returncode, 0, result.stderr)
            prefetch = T.read_calls(tmp, "prefetch")
            self.assertEqual([c["argv"][-1] for c in prefetch], ["SRR1"])
            sra_dir = tmp / "results" / "ngs" / "sra" / "SRR9984183"
            self.assertEqual(sorted(p.name for p in sra_dir.iterdir() if p.is_dir()), ["SRR1"])
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_prefetch_fallback.tsv"
            self.assertEqual(manifest.read_text().splitlines(), [
                "# fetchngs download manifest v1",
                "# sample\tSRR9984183",
                "path\tbytes\tintegrity",
                "ngs/sra/SRR9984183/SRR1\t-\tvdb-validate+md5",
            ])

        # Checksum-mismatch branch: locate md5 does not contain the local md5,
        # and a stale completion manifest is removed.
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            self.write_rows(tmp, with_fasp=True)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_prefetch_fallback.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd, {"VALID_MD5": "0" * 32})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("MD5 sum check failed", result.stderr)
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

        # Checksums-ok branch: curl is not called and the manifest records
        # the vdb-validate integrity token.
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            self.write_rows(tmp, with_fasp=True)
            result = T.run_rule(tmp, cmd, {"VDB_OUTPUT": "checksums ok"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(T.read_calls(tmp, "curl"), [])
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_prefetch_fallback.tsv"
            self.assertEqual(manifest.read_text().splitlines()[-1],
                             "ngs/sra/SRR9984183/SRR1\t-\tvdb-validate")

    def test_dbgap_certificate_ngc_and_jwt_forwarding(self):
        rows = [T.download_row(id="SRX1_SRR1", run_accession="SRR1", fastq_1="", fastq_aspera="")]
        for edits, flag, value, sample in (
            (T.EDITS_DBGAP_NGC, "--ngc", "dummy.ngc", "sra_prefetch_dbgap_sra_SRR9984183"),
            (T.EDITS_DBGAP_JWT, "--perm", "dummy.jwt", "sra_prefetch_dbgap_sra_SRR9984183"),
        ):
            cmd = T.debug_commands(edits)[sample]
            # `debug` redacts sensitive dbgap_key values; substitute the
            # configured value the engine passes at runtime.
            cmd = cmd.replace('"***"', '"%s"' % value)
            with T.test_workdir() as tmp:
                self.install_stubs(tmp)
                T.write_runinfo_owned(tmp, "SRR9984183", rows, T.DOWNLOAD_HEADER)
                result = T.run_rule(tmp, cmd, {"VALID_MD5": T.md5_hex(b"SRA-DATA")})
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = T.read_calls(tmp, "prefetch")[0]["argv"]
                idx = argv.index(flag)
                self.assertEqual(argv[idx + 1], value)

    def test_prefetch_failure_retries_five_times_and_fails(self):
        cmd = T.debug_commands()["sra_prefetch_fallback_sra_SRR9984183"]
        with T.test_workdir() as tmp:
            self.install_stubs(tmp)
            self.write_rows(tmp)
            manifest = tmp / "results" / "ngs" / "manifests" / "SRR9984183.sra_prefetch_fallback.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            result = T.run_rule(tmp, cmd, {"PREFETCH_FAIL": "1"})
            self.assertNotEqual(result.returncode, 0)
            prefetch = T.read_calls(tmp, "prefetch")
            self.assertEqual(len(prefetch), 5)
            sleeps = T.read_calls(tmp, "sleep")
            self.assertEqual([c["argv"][0] for c in sleeps], ["1", "2", "4", "8"])
            self.assertIn("Failed after 5 attempts", result.stderr)
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])


if __name__ == "__main__":
    unittest.main()
