#!/usr/bin/env python3
"""Executed offline tests for sra_to_samplesheet, every nf_core_pipeline target
and the downloadable-branch naming/skip/error branches."""
import csv
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import port_testlib as T  # noqa: E402
from test_branches_flow import RUNINFO_HEADER, runinfo_row  # noqa: E402

sys.path.insert(0, str(T.ROOT / "scripts"))
import sra_to_samplesheet  # noqa: E402

MAPPING_TEST = (
    'sample_mapping_fields = "experiment_accession,run_accession,sample_accession,'
    'experiment_alias,run_alias,sample_alias,experiment_title,sample_title,sample_description"'
)


def run_samplesheet(test, edits, rows=None, sample="SRR9984183", extra_files=None,
                    script_text=None):
    cmd = T.debug_commands(edits)["sra_to_samplesheet_sra_%s" % sample]
    with T.test_workdir() as tmp:
        T.write_runinfo_owned(tmp, sample, rows or [runinfo_row()], RUNINFO_HEADER)
        for rel, content in (extra_files or {}).items():
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        if script_text is not None:
            mutated = tmp / "mutated_sra_to_samplesheet.py"
            mutated.write_text(script_text, encoding="utf-8")
            self_cmd = cmd.replace(
                "scripts/sra_to_samplesheet.py", str(mutated), 1)
            assert self_cmd != cmd
            cmd = self_cmd
        result = T.run_rule(tmp, cmd)
        sheet = tmp / "results" / "ngs" / "samplesheet" / ("%s.samplesheet.csv" % sample)
        mappings = tmp / "results" / "ngs" / "samplesheet" / ("%s.mappings.csv" % sample)
        rows_out = []
        if sheet.is_file():
            with sheet.open(newline="", encoding="utf-8") as fh:
                rows_out = list(csv.reader(fh))
        maps_out = []
        if mappings.is_file():
            with mappings.open(newline="", encoding="utf-8") as fh:
                maps_out = list(csv.reader(fh))
        return result, rows_out, maps_out


class SamplesheetPipelineTest(unittest.TestCase):
    def test_all_nf_core_pipeline_targets(self):
        expectations = {
            "": [], "ampliseq": [("run", "")], "atacseq": [("replicate", "1")],
            "metatdenovo": [], "rnaseq": [("strandedness", "auto")],
            "sarek": [("patient", "SAMN1")], "taxprofiler": [("fasta", "")],
            "viralrecon": [],
        }
        for pipeline, extras in expectations.items():
            with self.subTest(pipeline=pipeline or "default"):
                edits = T.pipeline_edits(pipeline) if pipeline else ()
                result, rows, maps = run_samplesheet(self, edits)
                self.assertEqual(result.returncode, 0, result.stderr)
                header, row = rows[0], rows[1]
                self.assertEqual(header[:3], ["sample", "fastq_1", "fastq_2"])
                for key, value in extras:
                    self.assertEqual(row[header.index(key)], value)
                self.assertEqual(len([k for k in header[:3 + len(extras)] if k in
                                      ("strandedness", "replicate", "fasta", "run", "patient")]),
                                 len(extras))
                self.assertEqual(row[0], "SRX1")
                self.assertEqual(row[1], "results/ngs/fastq/SRX1_SRR9984183_1.fastq.gz")
                self.assertEqual(row[2], "results/ngs/fastq/SRX1_SRR9984183_2.fastq.gz")
                self.assertEqual(len(rows), 2)
                self.assertEqual(len(maps), 2)

        # mag 5.x columns
        result, rows, _ = run_samplesheet(self, T.pipeline_edits("mag"))
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(header[:8], [
            "sample", "run", "group", "short_reads_1", "short_reads_2",
            "short_reads_platform", "long_reads", "long_reads_platform",
        ])
        self.assertEqual(row[0], "SRX1")
        self.assertEqual(row[1], "SRR9984183")
        self.assertEqual(row[2], "PRJNA1")
        self.assertTrue(row[3].endswith("SRX1_SRR9984183_1.fastq.gz"))
        self.assertEqual(row[4], "results/ngs/fastq/SRX1_SRR9984183_2.fastq.gz")
        self.assertEqual(row[5], "ILLUMINA")
        self.assertEqual(row[6], "")
        self.assertEqual(row[7], "")

        # mag long-read row
        long_row = runinfo_row(instrument_platform="OXFORD_NANOPORE")
        result, rows, _ = run_samplesheet(self, T.pipeline_edits("mag"), rows=[long_row])
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(row[header.index("short_reads_1")], "")
        self.assertEqual(row[header.index("long_reads")],
                         "results/ngs/fastq/SRX1_SRR9984183_1.fastq.gz")
        self.assertEqual(row[header.index("long_reads_platform")], "OXFORD_NANOPORE")

        # detaxizer columns
        result, rows, _ = run_samplesheet(self, T.pipeline_edits("detaxizer"))
        header, row = rows[0], rows[1]
        self.assertEqual(header[:4], ["sample", "short_reads_fastq_1", "short_reads_fastq_2",
                                      "long_reads_fastq_1"])
        self.assertEqual(row[0], "SRX1_SRR9984183")
        self.assertEqual(row[1], "results/ngs/fastq/SRX1_SRR9984183_1.fastq.gz")
        self.assertEqual(row[3], "")

        # viralmetagenome columns
        result, rows, _ = run_samplesheet(self, T.pipeline_edits("viralmetagenome"))
        header, row = rows[0], rows[1]
        self.assertEqual(header[:4], ["sample", "group", "fastq_1", "fastq_2"])
        self.assertEqual(row[0], "SRR9984183")
        self.assertEqual(row[1], "SRX1")

    def test_download_branch_naming_skip_sample_names_and_error(self):
        # skip_download keeps ENA links, not local fastq paths.
        result, rows, _ = run_samplesheet(self, T.EDITS_SKIP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(rows[1][1], "ftp://example/SRR9984183_1.fastq.gz")

        # fastq-dl names by run accession.
        result, rows, _ = run_samplesheet(self, T.EDITS_FASTQDL)
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(row[header.index("fastq_1")],
                         "results/ngs/fastq/SRR9984183_1.fastq.gz")

        # --sample_names mapping overrides sample label and file prefix.
        result, rows, _ = run_samplesheet(
            self, (), extra_files={
                "results/ngs/metadata/sample_names.tsv":
                    "run_accession\tsample_name\tsample_label\n"
                    "SRR9984183\tCUSTOMNAME\tliver\n",
            })
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(row[header.index("sample")], "liver")
        self.assertEqual(row[header.index("fastq_1")],
                         "results/ngs/fastq/CUSTOMNAME_1.fastq.gz")

        # rnaseq strandedness override.
        edits = T.pipeline_edits("rnaseq") + [(
            'nf_core_rnaseq_strandedness = "auto"',
            'nf_core_rnaseq_strandedness = "reverse"',
        )]
        result, rows, _ = run_samplesheet(self, edits)
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(row[header.index("strandedness")], "reverse")

        # Invalid sample_mapping_fields fails closed.
        edits = [(MAPPING_TEST, 'sample_mapping_fields = "id"')]
        result, rows, _ = run_samplesheet(self, edits)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(rows, [])

    def test_fallback_opt_out_samplesheet_uses_ena_links_not_missing_paths(self):
        # download_method=ftp + fallback=false: a link-less row is skipped by
        # sra_fastq_ftp and must not point at a local ngs/fastq path that is
        # never produced; rows with a link keep their local path.
        rows_in = [
            runinfo_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="", fastq_2="", md5_1="", md5_2="",
                fastq_aspera="", single_end="true",
            ),
            runinfo_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1="ftp://example/SRR2.fastq.gz", fastq_2="",
                md5_1="a" * 32, md5_2="", single_end="true",
            ),
        ]
        result, rows, _ = run_samplesheet(
            self, T.EDITS_NOFALLBACK, rows=rows_in, sample="SRR9984183"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        header = rows[0]
        by_run = {row[header.index("run_accession")]: dict(zip(header, row)) for row in rows[1:]}
        self.assertEqual(by_run["SRR1"]["fastq_1"], "")
        self.assertEqual(by_run["SRR1"]["fastq_2"], "")
        self.assertEqual(
            by_run["SRR2"]["fastq_1"],
            "results/ngs/fastq/SRX2_SRR2.fastq.gz",
        )
        self.assertIn("sra_tools_fallback=false", result.stderr)

        # download_method=aspera + fallback=false: only rows with a fasp link
        # are downloaded by sra_fastq_aspera. Rows with only an FTP link keep
        # that ENA link instead of a dangling local path; link-less rows have
        # blank FastQ columns.
        asp_rows = [
            runinfo_row(
                id="SRX1_SRR1", run_accession="SRR1",
                fastq_1="", fastq_2="", md5_1="", md5_2="",
                fastq_aspera="fasp.example:/v/SRR1_1.fastq.gz;fasp.example:/v/SRR1_2.fastq.gz",
            ),
            runinfo_row(
                id="SRX2_SRR2", run_accession="SRR2",
                fastq_1="ftp://example/SRR2_1.fastq.gz",
                fastq_2="ftp://example/SRR2_2.fastq.gz",
                md5_1="a" * 32, md5_2="b" * 32,
                fastq_aspera="",
            ),
            runinfo_row(
                id="SRX3_SRR3", run_accession="SRR3",
                fastq_1="", fastq_2="", md5_1="", md5_2="",
                fastq_aspera="", single_end="true",
            ),
        ]
        result, rows, _ = run_samplesheet(
            self, T.EDITS_ASPERA + T.EDITS_NOFALLBACK, rows=asp_rows
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        header = rows[0]
        by_run = {row[header.index("run_accession")]: dict(zip(header, row)) for row in rows[1:]}
        self.assertEqual(
            by_run["SRR1"]["fastq_1"],
            "results/ngs/fastq/SRX1_SRR1_1.fastq.gz",
        )
        self.assertEqual(by_run["SRR2"]["fastq_1"], "ftp://example/SRR2_1.fastq.gz")
        self.assertEqual(by_run["SRR2"]["fastq_2"], "ftp://example/SRR2_2.fastq.gz")
        self.assertEqual(by_run["SRR3"]["fastq_1"], "")
        self.assertEqual(by_run["SRR3"]["fastq_2"], "")
        self.assertIn("sra_tools_fallback=false", result.stderr)

        # fastq-dl's triage runs unconditionally (upstream behaviour): the
        # opt-out must not drop link-less rows or change their sratools names.
        dl_rows = [runinfo_row(
            id="SRX1_SRR1", run_accession="SRR1",
            fastq_1="", fastq_2="", md5_1="", md5_2="",
            fastq_aspera="", single_end="true",
        )]
        result, rows, _ = run_samplesheet(
            self, T.EDITS_FASTQDL_NOARGS + T.EDITS_NOFALLBACK, rows=dl_rows
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        header, row = rows[0], rows[1]
        self.assertEqual(
            row[header.index("fastq_1")],
            "results/ngs/fastq/SRX1_SRR1.fastq.gz",
        )
        self.assertNotIn("sra_tools_fallback=false", result.stderr)

    def test_fallback_opt_out_mutation_reintroduces_missing_path(self):
        # Mutation self-test: removing the new fallback argument from the
        # workflow makes the old 11-arg script default to fallback=true and
        # emit a dangling local ngs/fastq path for the skipped link-less row.
        mutated = T.debug_commands_mutated([
            ("sra_tools_fallback = true", "sra_tools_fallback = false"),
            (' \\"{config.sra_tools_fallback}\\"', ""),
        ])["sra_to_samplesheet_sra_SRR9984183"]
        row = runinfo_row(
            id="SRX1_SRR1", run_accession="SRR1",
            fastq_1="", fastq_2="", md5_1="", md5_2="",
            fastq_aspera="", single_end="true",
        )
        with T.test_workdir() as tmp:
            T.write_runinfo_owned(tmp, "SRR9984183", [row], RUNINFO_HEADER)
            result = T.run_rule(tmp, mutated)
            self.assertEqual(result.returncode, 0, result.stderr)
            sheet = tmp / "results" / "ngs" / "samplesheet" / "SRR9984183.samplesheet.csv"
            with sheet.open(newline="", encoding="utf-8") as fh:
                rows = list(csv.reader(fh))
            header = rows[0]
            values = dict(zip(header, rows[1]))
            self.assertTrue(
                values["fastq_1"].endswith("/ngs/fastq/SRX1_SRR1.fastq.gz"),
                values["fastq_1"],
            )
            self.assertNotIn("sra_tools_fallback=false", result.stderr)


    def test_ftp_fasp_only_row_fails_loudly_and_mutation(self):
        # A run with a fasp link (fastq_aspera) but no FTP link (fastq_1)
        # under download_method = 'ftp' is sent to the FTP arm by upstream's
        # `branch` closure, where SRA_FASTQ_FTP fails on the empty fastq_1.
        # It is not link-less, so the sra-tools fallback does not take it.
        # The samplesheet must fail instead of emitting local ngs/fastq paths
        # that no rule ever downloads.
        fasp_row = runinfo_row(
            id="SRX1_SRR1", run_accession="SRR1",
            fastq_1="", fastq_2="", md5_1="", md5_2="",
            fastq_aspera="fasp.example:/v/SRR1_1.fastq.gz",
            single_end="true",
        )
        for label, edits in (("fallback-on", ()), ("fallback-off", T.EDITS_NOFALLBACK)):
            with self.subTest(label=label):
                result, rows, maps = run_samplesheet(self, edits, rows=[fasp_row])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SRR1 has no FTP link (fastq_1)", result.stderr)
                self.assertIn("fastq_aspera", result.stderr)
                self.assertIn("download_method = 'aspera'", result.stderr)
                self.assertEqual(rows, [])
                self.assertEqual(maps, [])

        with self.assertRaises(ValueError):
            sra_to_samplesheet.build_pipeline_map(
                fasp_row, {}, "", "auto", "results", "ftp", False, True)

        # --skip_download fetches nothing, so the row is still valid there:
        # ENA links (blank here) are emitted, not local paths.
        result, rows, _ = run_samplesheet(self, T.EDITS_SKIP, rows=[fasp_row])
        self.assertEqual(result.returncode, 0, result.stderr)
        by = dict(zip(rows[0], rows[1]))
        self.assertEqual(by["fastq_1"], "")
        self.assertEqual(by["fastq_2"], "")

        # Mutation self-test: removing both guards restores the old behavior
        # (exit 0 with a dangling local ngs/fastq path for the fasp-only row).
        script = (T.ROOT / "scripts" / "sra_to_samplesheet.py").read_text(
            encoding="utf-8")
        start = script.index(
            "    if not skip_download:\n        # Fail before writing")
        end = script.index("    samplesheet_lines =", start)
        map_block = (
            "    elif ftp_fasp_only(row, download_method):\n"
            "        raise ValueError(ftp_fasp_only_message(row))\n"
        )
        self.assertIn(map_block, script)
        mutated = script[:start] + script[end:]
        mutated = mutated.replace(map_block, "", 1)
        result, rows, _ = run_samplesheet(
            self, (), rows=[fasp_row], script_text=mutated)
        self.assertEqual(result.returncode, 0, result.stderr)
        by = dict(zip(rows[0], rows[1]))
        self.assertEqual(by["fastq_1"], "results/ngs/fastq/SRX1_SRR1.fastq.gz")


class DownloadMethodScriptGuardTest(unittest.TestCase):
    def run_script(self, tmp, method, script=None):
        script_path = T.ROOT / "scripts" / "sra_to_samplesheet.py"
        if script is not None:
            script_path = tmp / "mutated_sra_to_samplesheet.py"
            script_path.write_text(script, encoding="utf-8")
        cmd = (
            'python3 %s in.tsv out.csv map.csv results "" auto "" %s "" false'
            % (script_path, method)
        )
        return T.run_rule(tmp, cmd)

    def test_script_rejects_unported_and_invalid_download_methods_and_mutation(self):
        for method in ("aws", "bogus"):
            with self.subTest(method=method):
                with T.test_workdir() as tmp:
                    T.write_tsv(tmp / "in.tsv", [runinfo_row()], RUNINFO_HEADER)
                    result = self.run_script(tmp, method)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("invalid value '%s'" % method, result.stderr)
                    self.assertIn(
                        "Allowed: [ftp, sratools, aspera, fastq-dl]", result.stderr)
                    self.assertFalse((tmp / "out.csv").exists())
                    self.assertFalse((tmp / "map.csv").exists())

            # Mutation self-test: removing the script guard lets the script
            # write samplesheet outputs for the unsupported value.
            with T.test_workdir() as tmp:
                T.write_tsv(tmp / "in.tsv", [runinfo_row()], RUNINFO_HEADER)
                script = (
                    T.ROOT / "scripts" / "sra_to_samplesheet.py"
                ).read_text(encoding="utf-8")
                start = script.index(
                    "    if download_method not in SUPPORTED_DOWNLOAD_METHODS:\n")
                end = script.index("\n    with open(tsv_in", start)
                mutated = script[:start] + script[end:]
                result = self.run_script(tmp, method, script=mutated)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((tmp / "out.csv").exists())


if __name__ == "__main__":
    unittest.main()
