#!/usr/bin/env python3
"""Focused tests for the oxo-flow-fetchngs port helper scripts.

Run from the repository root with `python3 -m unittest discover -s test -p
'test_*.py' -v` (test/run.sh does this). The upstream 2.0.0 scripts carry
their own offline `--self-test` checks, which are also exercised here.
"""

import csv
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import sample_names  # noqa: E402
import sra_to_samplesheet  # noqa: E402


RUNINFO_HEADER = [
    "id",
    "run_accession",
    "experiment_accession",
    "sample_accession",
    "secondary_sample_accession",
    "study_accession",
    "secondary_study_accession",
    "library_layout",
    "library_strategy",
    "instrument_platform",
    "scientific_name",
    "sample_title",
    "experiment_title",
    "fastq_1",
    "fastq_2",
    "md5_1",
    "md5_2",
    "single_end",
    "fastq_aspera",
]


def run_row(**overrides):
    row = dict.fromkeys(RUNINFO_HEADER, "")
    row.update(
        {
            "id": "SRX1_SRR1",
            "run_accession": "SRR1",
            "experiment_accession": "SRX1",
            "sample_accession": "SAMN1",
            "study_accession": "PRJNA1",
            "secondary_study_accession": "SRP1",
            "library_layout": "PAIRED",
            "library_strategy": "RNA-Seq",
            "instrument_platform": "ILLUMINA",
            "scientific_name": "Homo sapiens",
            "fastq_1": "ftp.sra.ebi.ac.uk/vol1/SRR1_1.fastq.gz",
            "fastq_2": "ftp.sra.ebi.ac.uk/vol1/SRR1_2.fastq.gz",
            "md5_1": "aaa",
            "md5_2": "bbb",
            "single_end": "false",
            "fastq_aspera": "fasp.sra.ebi.ac.uk:/vol1/SRR1_1.fastq.gz;fasp.sra.ebi.ac.uk:/vol1/SRR1_2.fastq.gz",
        }
    )
    row.update(overrides)
    return row


def write_tsv(path, rows, header=RUNINFO_HEADER):
    with open(path, "w", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=header, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_sample_names(path, rows, delimiter=","):
    with open(path, "w", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=["accession", "name", "sample"], delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


class CheckIdsTest(unittest.TestCase):
    def run_check(self, tmp, content, selected=None):
        ids = os.path.join(tmp, "ids.txt")
        out = os.path.join(tmp, "out.txt")
        sra = os.path.join(tmp, "sra.txt")
        pride = os.path.join(tmp, "pride.txt")
        with open(ids, "w") as fout:
            fout.write(content)
        command = [sys.executable, os.path.join(SCRIPTS, "check_ids.py"), ids, out, sra, pride]
        if selected is not None:
            command += ["--selected", selected]
        result = subprocess.run(command, capture_output=True, text=True)
        outputs = []
        for path in (out, sra, pride):
            if os.path.exists(path):
                with open(path) as fin:
                    outputs.append(fin.read().splitlines())
            else:
                outputs.append(None)
        return result, outputs

    def test_accepts_sra_and_pride_ids_and_splits_by_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, (all_ids, sra_ids, pride_ids) = self.run_check(
                tmp, "SRR1\nPXD000001\nSRR1\n\nGSM123\n"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(all_ids, ["SRR1", "PXD000001", "GSM123"])
            self.assertEqual(sra_ids, ["SRR1", "GSM123"])
            self.assertEqual(pride_ids, ["PXD000001"])

    def test_selected_samples_filter_the_source_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, (all_ids, sra_ids, pride_ids) = self.run_check(
                tmp,
                "SRR1\nSRR2\nPXD000001\n",
                selected="SRR1,PXD000001",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            # the manifests follow the selected sample domain
            self.assertEqual(all_ids, ["SRR1", "PXD000001"])
            self.assertEqual(sra_ids, ["SRR1"])
            self.assertEqual(pride_ids, ["PXD000001"])

    def test_selected_sample_can_come_from_a_sheet_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, (all_ids, sra_ids, pride_ids) = self.run_check(
                tmp,
                "SRR1\nPXD000001\n",
                selected="SRX9504942",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            # the sheet's sample is the effective channel even when the
            # fixture ids file does not list it
            self.assertEqual(all_ids, ["SRX9504942"])
            self.assertEqual(sra_ids, ["SRX9504942"])
            self.assertEqual(pride_ids, [])

    def test_invalid_selected_sample_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, outputs = self.run_check(tmp, "SRR1\n", selected="not-an-id")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("sample selection", result.stderr)
            self.assertTrue(all(path is None for path in outputs))

    def test_custom_ena_fields_must_include_the_minimal_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, outputs = self.run_check(
                tmp, "SRR1\n", selected="SRR1"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            # A direct check with a custom list missing fastq_ftp must fail.
            ids = os.path.join(tmp, "ids.txt")
            out = os.path.join(tmp, "o.txt")
            sra = os.path.join(tmp, "s.txt")
            pride = os.path.join(tmp, "p.txt")
            result = subprocess.run(
                [
                    sys.executable,
                    os.path.join(SCRIPTS, "check_ids.py"),
                    ids,
                    out,
                    sra,
                    pride,
                    "--selected",
                    "SRR1",
                    "--ena-metadata-fields",
                    "run_accession,experiment_accession,library_layout,fastq_md5",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Minimally required fields", result.stderr)

    def test_rejects_short_pride_and_lowercase(self):
        with tempfile.TemporaryDirectory() as tmp:
            result, outputs = self.run_check(tmp, "PXD00001\nsrr1\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PRIDE", result.stderr)
            self.assertTrue(all(path is None for path in outputs))


class RuninfoTest(unittest.TestCase):
    def test_self_tests_pass(self):
        for script in ("sra_ids_to_runinfo.py", "sra_ncbi_lookup.py"):
            result = subprocess.run(
                [sys.executable, "-I", os.path.join(SCRIPTS, script), "--self-test"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("self-test passed", result.stdout)

    def test_runinfo_to_ftp_uses_unix_newlines_and_one_header(self):
        raw_header = [
            "run_accession",
            "experiment_accession",
            "library_layout",
            "fastq_ftp",
            "fastq_md5",
        ]
        raw = {
            "run_accession": "SRR1",
            "experiment_accession": "SRX1",
            "library_layout": "PAIRED",
            "fastq_ftp": "ftp.sra.ebi.ac.uk/vol1/SRR1_1.fastq.gz;ftp.sra.ebi.ac.uk/vol1/SRR1_2.fastq.gz",
            "fastq_md5": "aaa;bbb",
        }
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "SRX1.runinfo.tsv")
            out = os.path.join(tmp, "SRX1.runinfo_ftp.tsv")
            write_tsv(source, [raw], raw_header)
            subprocess.run(
                [
                    sys.executable,
                    os.path.join(SCRIPTS, "sra_runinfo_to_ftp.py"),
                    source,
                    out,
                ],
                check=True,
            )
            with open(out, "rb") as fin:
                data = fin.read()
            self.assertNotIn(b"\r", data)
            lines = data.decode().splitlines()
            self.assertEqual(lines[0].split("\t")[0], "id")
            self.assertEqual(lines[0].count("run_accession"), 1)
            self.assertEqual(lines[1].split("\t")[:2], ["SRX1_SRR1", "SRR1"])


class SamplesheetTest(unittest.TestCase):
    def make_runinfo(self, tmp, rows):
        path = os.path.join(tmp, "SRX1.runinfo_ftp.tsv")
        write_tsv(path, rows)
        return path

    def run_samplesheet(self, tmp, tsv, pipeline="", mapping="", download_method="ftp",
                        lookup="", skip="false"):
        out = os.path.join(tmp, "sheet.csv")
        mappings = os.path.join(tmp, "maps.csv")
        subprocess.run(
            [
                sys.executable,
                os.path.join(SCRIPTS, "sra_to_samplesheet.py"),
                tsv,
                out,
                mappings,
                os.path.join(tmp, "results"),
                pipeline,
                "auto",
                mapping,
                download_method,
                lookup,
                skip,
            ],
            check=True,
        )
        with open(out, newline="") as fin:
            return list(csv.reader(fin)), mappings

    def test_default_names_and_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            rows, _ = self.run_samplesheet(tmp, tsv)
            header, values = rows[0], rows[1]
            self.assertEqual(header[:2], ["sample", "fastq_1"])
            self.assertEqual(values[0], "SRX1")
            self.assertTrue(values[1].endswith("/ngs/fastq/SRX1_SRR1_1.fastq.gz"))
            self.assertTrue(values[2].endswith("/ngs/fastq/SRX1_SRR1_2.fastq.gz"))

    def test_skip_download_keeps_ena_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            rows, _ = self.run_samplesheet(tmp, tsv, skip="true")
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["fastq_1"], "ftp.sra.ebi.ac.uk/vol1/SRR1_1.fastq.gz")
            self.assertEqual(values["fastq_2"], "ftp.sra.ebi.ac.uk/vol1/SRR1_2.fastq.gz")

    def test_mag_with_skip_download_keeps_ena_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            rows, _ = self.run_samplesheet(tmp, tsv, pipeline="mag", skip="true")
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["short_reads_1"], "ftp.sra.ebi.ac.uk/vol1/SRR1_1.fastq.gz")
            self.assertEqual(values["short_reads_2"], "ftp.sra.ebi.ac.uk/vol1/SRR1_2.fastq.gz")

    def test_sratools_naming_is_fasterq_style(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            rows, _ = self.run_samplesheet(tmp, tsv, download_method="sratools")
            values = dict(zip(rows[0], rows[1]))
            self.assertTrue(values["fastq_1"].endswith("/SRX1_SRR1_1.fastq.gz"))
            self.assertTrue(values["fastq_2"].endswith("/SRX1_SRR1_2.fastq.gz"))

    def test_mag_5_columns_short_and_long_reads(self):
        rows_in = [
            run_row(),
            run_row(
                id="SRX2_SRR2",
                run_accession="SRR2",
                experiment_accession="SRX2",
                study_accession="PRJNA2",
                instrument_platform="OXFORD_NANOPORE",
                fastq_2="",
                md5_2="",
                single_end="true",
            ),
            run_row(
                id="SRX3_SRR3",
                run_accession="SRR3",
                experiment_accession="SRX3",
                study_accession="PRJNA3",
                instrument_platform="PACBIO_SMRT",
                fastq_2="",
                md5_2="",
                single_end="true",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, rows_in)
            rows, _ = self.run_samplesheet(tmp, tsv, pipeline="mag")
            self.assertEqual(
                rows[0][:8],
                [
                    "sample",
                    "run",
                    "group",
                    "short_reads_1",
                    "short_reads_2",
                    "short_reads_platform",
                    "long_reads",
                    "long_reads_platform",
                ],
            )
            by_run = {row[1]: dict(zip(rows[0], row)) for row in rows[1:]}
            self.assertEqual(by_run["SRR1"]["short_reads_platform"], "ILLUMINA")
            self.assertTrue(by_run["SRR1"]["short_reads_1"].endswith("SRX1_SRR1_1.fastq.gz"))
            self.assertTrue(by_run["SRR2"]["long_reads"].endswith("SRX2_SRR2.fastq.gz"))
            self.assertEqual(by_run["SRR2"]["long_reads_platform"], "OXFORD_NANOPORE")
            self.assertEqual(by_run["SRR2"]["short_reads_1"], "")
            self.assertTrue(by_run["SRR3"]["long_reads"].endswith("SRX3_SRR3.fastq.gz"))
            self.assertEqual(by_run["SRR3"]["long_reads_platform"], "")
            self.assertEqual(by_run["SRR1"]["group"], "PRJNA1")

    def test_detaxizer_one_row_per_run(self):
        rows_in = [run_row(), run_row(id="SRX2_SRR2", run_accession="SRR2", experiment_accession="SRX2", instrument_platform="OXFORD_NANOPORE", fastq_2="", single_end="true")]
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, rows_in)
            rows, _ = self.run_samplesheet(tmp, tsv, pipeline="detaxizer")
            self.assertEqual(
                rows[0][:4],
                ["sample", "short_reads_fastq_1", "short_reads_fastq_2", "long_reads_fastq_1"],
            )
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["sample"], "SRX1_SRR1")
            values2 = dict(zip(rows[0], rows[2]))
            self.assertEqual(values2["sample"], "SRX2_SRR2")
            self.assertEqual(values2["short_reads_fastq_1"], "")
            self.assertTrue(values2["long_reads_fastq_1"].endswith("SRX2_SRR2.fastq.gz"))

    def test_viralmetagenome_sample_is_run_and_group_is_experiment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            rows, _ = self.run_samplesheet(tmp, tsv, pipeline="viralmetagenome")
            self.assertEqual(rows[0][:4], ["sample", "group", "fastq_1", "fastq_2"])
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["sample"], "SRR1")
            self.assertEqual(values["group"], "SRX1")

    def test_sample_names_prefix_and_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            lookup = os.path.join(tmp, "sample_names.tsv")
            with open(lookup, "w", newline="") as fout:
                writer = csv.writer(fout, delimiter="\t", lineterminator="\n")
                writer.writerow(["run_accession", "sample_name", "sample_label"])
                writer.writerow(["SRR1", "SRR1_liver", "liver"])
            rows, _ = self.run_samplesheet(tmp, tsv, lookup=lookup)
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["sample"], "liver")
            self.assertTrue(values["fastq_1"].endswith("/ngs/fastq/SRR1_liver_1.fastq.gz"))
            self.assertNotIn("geo_series", rows[0])

    def test_sample_names_lookup_columns_are_appended(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            lookup = os.path.join(tmp, "sample_names.tsv")
            with open(lookup, "w", newline="") as fout:
                writer = csv.writer(fout, delimiter="\t", lineterminator="\n")
                writer.writerow(["run_accession", "sample_name", "sample_label", "geo_status", "geo_sample", "geo_series"])
                writer.writerow(["SRR1", "SRR1_liver", "liver", "found", "GSM1", "GSE1"])
            rows, _ = self.run_samplesheet(tmp, tsv, lookup=lookup, mapping="run_accession,geo_series")
            self.assertEqual(rows[0][-3:], ["geo_status", "geo_sample", "geo_series"])
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["geo_series"], "GSE1")
            with open(os.path.join(tmp, "maps.csv")) as fin:
                maps = fin.read().splitlines()
            self.assertEqual(maps[0], '"sample","run_accession","geo_series"')
            self.assertEqual(maps[1], '"liver","SRR1","GSE1"')

    def test_lookup_fields_are_collected_from_every_row(self):
        # Regression: scanning only the first lookup row silently dropped
        # columns that appear on later rows (or on a heterogeneous mapping).
        # The helper returns every row's columns in canonical upstream
        # ncbiLookupFields() order, then extras in first-seen order, and
        # ignores reserved keys and ragged DictReader `None` keys.
        lookup = {
            "SRR1": {
                "run_accession": "SRR1",
                "sample_name": "SRR1_liver",
                "sample_label": "liver",
                "geo_status": "found",
                "custom_extra": "x",
            },
            "SRR2": {
                "run_accession": "SRR2",
                "sample_name": "SRR2_liver",
                "sample_label": "liver",
                "ncbi_scientific_name": "Homo sapiens",
                "geo_series": "GSE1",
                "geo_sample": "GSM1",
                None: ["ragged-extra"],
            },
        }
        self.assertEqual(
            sra_to_samplesheet.collect_lookup_fields(lookup),
            ["geo_status", "geo_sample", "geo_series", "ncbi_scientific_name", "custom_extra"],
        )
        # An end-to-end lookup file with a later-row value still drives the
        # samplesheet header and row values for every listed column.
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row(), run_row(
                id="SRX2_SRR2", run_accession="SRR2", experiment_accession="SRX2",
            )])
            path = os.path.join(tmp, "sample_names.tsv")
            with open(path, "w", newline="") as fout:
                writer = csv.writer(fout, delimiter="\t", lineterminator="\n")
                writer.writerow(["run_accession", "sample_name", "sample_label",
                                 "geo_status", "geo_series"])
                writer.writerow(["SRR1", "SRR1_liver", "liver", "found", "GSE1"])
                writer.writerow(["SRR2", "SRR2_liver", "liver", "found", "GSE2"])
            rows, _ = self.run_samplesheet(tmp, tsv, lookup=path)
            self.assertEqual(rows[0][-2:], ["geo_status", "geo_series"])
            self.assertEqual(dict(zip(rows[0], rows[1]))["geo_series"], "GSE1")
            self.assertEqual(dict(zip(rows[0], rows[2]))["geo_series"], "GSE2")

    def test_sample_names_with_skip_download_uses_labels_and_ena_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            lookup = os.path.join(tmp, "sample_names.tsv")
            with open(lookup, "w", newline="") as fout:
                writer = csv.writer(fout, delimiter="\t", lineterminator="\n")
                writer.writerow(["run_accession", "sample_name", "sample_label", "geo_status"])
                writer.writerow(["SRR1", "SRR1_liver", "liver", "found"])
            rows, _ = self.run_samplesheet(tmp, tsv, lookup=lookup, skip="true")
            values = dict(zip(rows[0], rows[1]))
            self.assertEqual(values["sample"], "liver")
            self.assertEqual(values["fastq_1"], "ftp.sra.ebi.ac.uk/vol1/SRR1_1.fastq.gz")
            self.assertEqual(values["geo_status"], "found")

    def test_mapping_fields_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tsv = self.make_runinfo(tmp, [run_row()])
            result = subprocess.run(
                [
                    sys.executable,
                    os.path.join(SCRIPTS, "sra_to_samplesheet.py"),
                    tsv,
                    os.path.join(tmp, "sheet.csv"),
                    os.path.join(tmp, "maps.csv"),
                    os.path.join(tmp, "results"),
                    "",
                    "auto",
                    "not_a_column",
                    "ftp",
                    "",
                    "false",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Invalid option for '--sample_mapping_fields'", result.stderr)


class SampleNamesTest(unittest.TestCase):
    def meta(self, **overrides):
        meta = {
            "id": "SRX1_SRR1",
            "run_accession": "SRR1",
            "experiment_accession": "SRX1",
            "sample_accession": "SAMN1",
            "secondary_sample_accession": "SRS1",
            "study_accession": "PRJNA1",
            "secondary_study_accession": "SRP1",
            "library_strategy": "RNA-Seq",
            "single_end": False,
            "scientific_name": "Homo sapiens",
            "sample_title": "liver",
            "experiment_title": "RNA-Seq of liver",
        }
        meta.update(overrides)
        return meta

    def test_parse_csv_and_tsv_and_bom_crlf(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "names.csv")
            with open(csv_path, "w", newline="") as fout:
                fout.write("accession,name,sample\nSRR1,{run_accession}_liver,\nSRX2,0001,{geo_sample|experiment_accession}_x\n")
            rows = sample_names.parse_sample_names(csv_path)
            self.assertEqual(
                rows,
                [
                    {"accession": "SRR1", "name": "{run_accession}_liver", "sample": None},
                    {"accession": "SRX2", "name": "0001", "sample": "{geo_sample|experiment_accession}_x"},
                ],
            )
            tsv_path = os.path.join(tmp, "names.tsv")
            with open(tsv_path, "wb") as fout:
                fout.write(b"\xef\xbb\xbfaccession\tname\r\nGSM1\t{run_accession}\r\n")
            rows = sample_names.parse_sample_names(tsv_path)
            self.assertEqual(rows[0]["accession"], "GSM1")
            self.assertIsNone(rows[0]["sample"])

    def test_parse_rejects_bad_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.csv")
            write_sample_names(
                path,
                [
                    {"accession": "SRR1", "name": "P0.ESC", "sample": ""},
                    {"accession": "SRR2", "name": "{scientific_name|}", "sample": ""},
                ],
            )
            with self.assertRaises(sample_names.SampleNamesError) as error:
                sample_names.parse_sample_names(path)
            self.assertIn("Error for field 'name' (P0.ESC)", str(error.exception))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dup.csv")
            write_sample_names(
                path,
                [
                    {"accession": "SRR1", "name": "first", "sample": ""},
                    {"accession": "SRR1", "name": "second", "sample": ""},
                ],
            )
            with self.assertRaises(sample_names.SampleNamesError) as error:
                sample_names.parse_sample_names(path)
            self.assertIn("Detected duplicate entries", str(error.exception))

    def test_check_rejects_fastqdl_and_unknown_fields(self):
        rows = [{"accession": "SRR1", "name": "{collection_date}", "sample": None}]
        with self.assertRaises(sample_names.SampleNamesError):
            sample_names.check_sample_names(rows, "fastq-dl", "")
        with self.assertRaises(sample_names.SampleNamesError):
            sample_names.check_sample_names(rows, "ftp", "run_accession,experiment_accession")
        sample_names.check_sample_names(rows, "ftp", "run_accession,collection_date")

    def test_ncbi_lookup_is_needed_only_for_geo_names(self):
        run_row = [{"accession": "SRR1", "name": "{run_accession}_{scientific_name}", "sample": None}]
        self.assertFalse(sample_names.sample_names_need_ncbi(run_row))
        self.assertTrue(
            sample_names.sample_names_need_ncbi(
                [{"accession": "GSM1", "name": "{run_accession}", "sample": None}]
            )
        )
        self.assertTrue(
            sample_names.sample_names_need_ncbi(
                [{"accession": "SRR1", "name": "{geo_sample|experiment_accession}", "sample": None}]
            )
        )
        self.assertTrue(
            sample_names.sample_names_need_ncbi(
                [{"accession": "SRR1", "name": "{run_accession}", "sample": "{ncbi_scientific_name}"}]
            )
        )

    def test_resolution_precedence_and_report(self):
        metas = [
            self.meta(),
            self.meta(id="SRX1_SRR2", run_accession="SRR2"),
            self.meta(id="SRX2_SRR3", run_accession="SRR3", experiment_accession="SRX2"),
        ]
        rows = [
            {"accession": "SRP1", "name": "{run_accession}_study", "sample": None},
            {"accession": "SRR1", "name": "{run_accession}_run", "sample": None},
            {"accession": "SRX2", "name": "{run_accession}_experiment", "sample": "group_x"},
        ]
        named, report, problems, warnings = sample_names.resolve_sample_names(metas, rows, [])
        by_run = {meta["run_accession"]: meta for meta in named}
        self.assertEqual(by_run["SRR1"]["sample_name"], "SRR1_run")
        self.assertEqual(by_run["SRR2"]["sample_name"], "SRR2_study")
        self.assertEqual(by_run["SRR3"]["sample_name"], "SRR3_experiment")
        self.assertEqual(by_run["SRR3"]["sample_label"], "group_x")
        self.assertEqual(problems, [])
        report_rows = [line.split("\t") for line in report.splitlines()]
        self.assertEqual(report_rows[0], sample_names.REPORT_COLUMNS)
        statuses = {row[0]: row[7] for row in report_rows[1:] if row[0]}
        self.assertEqual(statuses["SRR1"], "named")
        self.assertEqual(statuses["SRR2"], "named")
        self.assertEqual(statuses["SRR3"], "named")
        self.assertFalse(any(row[7] == "unused" for row in report_rows))

    def test_resolution_detects_collisions(self):
        metas = [
            self.meta(id="SRX1_SRR1", run_accession="SRR1", sample_accession="SAMN1"),
            self.meta(id="SRX1_SRR2", run_accession="SRR2", sample_accession="SAMN2"),
        ]
        rows = [
            {"accession": "SRR1", "name": "same", "sample": "shared"},
            {"accession": "SRR2", "name": "same", "sample": "shared"},
        ]
        named, report, problems, warnings = sample_names.resolve_sample_names(metas, rows, [])
        self.assertTrue(any("would all write" in problem for problem in problems))
        # upstream still carries the names in `named`; the run fails before downloads
        self.assertEqual(named[0]["sample_name"], "same")

    def test_resolution_detects_shared_sample_problems(self):
        metas = [
            self.meta(id="SRX1_SRR1", run_accession="SRR1", sample_accession="SAMN1"),
            self.meta(
                id="SRX1_SRR2",
                run_accession="SRR2",
                sample_accession="SAMN2",
                single_end=True,
                library_strategy="WGS",
            ),
        ]
        rows = [
            {"accession": "SRR1", "name": "{run_accession}_a", "sample": "shared"},
            {"accession": "SRR2", "name": "{run_accession}_b", "sample": "shared"},
        ]
        named, report, problems, warnings = sample_names.resolve_sample_names(metas, rows, [])
        self.assertTrue(any("mixes single-end and paired-end runs" in problem for problem in problems))
        self.assertTrue(any("has RNA-Seq and WGS runs" in problem for problem in problems))
        self.assertTrue(any("groups SAMN1, SAMN2" in warning for warning in warnings))

    def test_resolution_warns_when_one_experiment_spans_samples(self):
        metas = [
            self.meta(id="SRX1_SRR1", run_accession="SRR1"),
            self.meta(id="SRX1_SRR2", run_accession="SRR2"),
        ]
        rows = [
            {"accession": "SRR1", "name": "{run_accession}", "sample": "left"},
            {"accession": "SRR2", "name": "{run_accession}", "sample": "right"},
        ]
        _, _, problems, warnings = sample_names.resolve_sample_names(metas, rows, [])
        self.assertEqual(problems, [])
        self.assertTrue(any("2 runs in 2 samples" in warning for warning in warnings))

    def test_resolution_marks_shadowed_row_unused(self):
        metas = [
            self.meta(id="SRX1_SRR1", run_accession="SRR1"),
            self.meta(id="SRX1_SRR2", run_accession="SRR2"),
        ]
        rows = [
            {"accession": "SRX1", "name": "{run_accession}_experiment", "sample": None},
            {"accession": "SRR1", "name": "{run_accession}_run", "sample": None},
            {"accession": "SRR2", "name": "{run_accession}_run", "sample": None},
        ]
        _, report, problems, warnings = sample_names.resolve_sample_names(metas, rows, [])
        self.assertEqual(problems, [])
        unused = [line.split("\t") for line in report.splitlines() if line.split("\t")[7:8] == ["unused"]]
        self.assertEqual(len(unused), 1)
        self.assertEqual(unused[0][2], "SRX1")

    def test_ncbi_fields_are_attached(self):
        metas = [self.meta(), self.meta(id="SRX2_SRR2", run_accession="SRR2", experiment_accession="SRX2")]
        rows = [{"accession": "GSM100", "name": "{run_accession}_{geo_sample}_{ncbi_scientific_name}", "sample": "{geo_sample}"}]
        lookup_rows = [
            {
                "run_accession": "SRR1",
                "experiment_accession": "SRX1",
                "geo_status": "found",
                "geo_sample": "GSM100",
                "geo_series": "GSE1",
                "geo_title": "liver",
                "geo_organism": "Homo sapiens",
                "ncbi_scientific_name": "Homo sapiens",
            }
        ]
        named, report, problems, warnings = sample_names.resolve_sample_names(metas, rows, lookup_rows)
        by_run = {meta["run_accession"]: meta for meta in named}
        self.assertEqual(by_run["SRR1"]["sample_name"], "SRR1_GSM100_Homo_sapiens")
        self.assertEqual(by_run["SRR1"]["sample_label"], "GSM100")
        self.assertEqual(by_run["SRR1"]["geo_series"], "GSE1")
        self.assertEqual(problems, [])

    def test_geo_multiple_gsm_is_a_problem(self):
        metas = [self.meta()]
        rows = [{"accession": "GSM100", "name": "{run_accession}_{geo_sample}", "sample": None}]
        lookup_rows = [
            {
                "run_accession": "SRR1",
                "experiment_accession": "SRX1",
                "geo_status": "multiple_gsm",
                "geo_sample": "GSM100;GSM101",
                "geo_series": "",
                "geo_title": "",
                "geo_organism": "",
                "ncbi_scientific_name": "",
            }
        ]
        _, _, problems, _ = sample_names.resolve_sample_names(metas, rows, lookup_rows)
        self.assertTrue(any("GEO links SRX1 to GSM100 and GSM101" in problem for problem in problems))


class InlineShellContractTest(unittest.TestCase):
    def test_download_rules_key_sample_names_by_run_accession(self):
        with open(os.path.join(ROOT, "main.oxoflow"), encoding="utf-8") as fin:
            workflow = fin.read()
        # --sample_names mappings are keyed by run_accession, not by the
        # <experiment>_<run> id; a lookup by id silently falls back to the
        # default name (live bug).
        self.assertNotIn('sample_name_prefix "$run_id" "$run_id"', workflow)
        self.assertGreaterEqual(workflow.count('sample_name_prefix "$run" "$run_id"'), 2)
        for name in os.listdir(SCRIPTS):
            if not name.endswith(".sh"):
                continue
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as fin:
                script = fin.read()
            self.assertNotIn('sample_name_prefix "$run_id" "$run_id"', script, name)

    def test_aggregate_rules_use_the_classified_manifest(self):
        with open(os.path.join(ROOT, "main.oxoflow"), encoding="utf-8") as fin:
            workflow = fin.read()
        # Injected samples_<group> keys are pruned when --samples @sheet.tsv
        # drops the group; aggregate rules must not reference them.
        self.assertNotIn("samples_sra", workflow)
        self.assertIn("sra_ids.txt", workflow)
        self.assertIn("pride_ids.txt", workflow)
        self.assertIn('--selected', workflow)

    def test_metadata_rules_fail_loudly_through_set_e(self):
        with open(os.path.join(ROOT, "main.oxoflow"), encoding="utf-8") as fin:
            workflow = fin.read()
        # Every inline rule shell uses full strict mode (including pipefail);
        # the old bare `set -eu` is forbidden everywhere.
        shells = re.findall(r'shell = """\n(.*?)"""', workflow, re.DOTALL)
        self.assertTrue(shells)
        for shell in shells:
            self.assertTrue(
                shell.startswith("set -euo pipefail\n"),
                "inline rule shell lacks `set -euo pipefail`: %r" % shell[:100],
            )
        self.assertNotIn("set -eu\n", workflow)
        for name in sorted(os.listdir(SCRIPTS)):
            if not name.endswith(".sh"):
                continue
            with open(os.path.join(SCRIPTS, name), encoding="utf-8") as fin:
                script = fin.read()
            self.assertNotIn("set -eu\n", script, name)
            if name in (
                "sra_prefetch_runs.sh",
                "sra_fastq_sratools_runs.sh",
                "sra_fastq_ftp_aspera_runs.sh",
            ):
                self.assertTrue(script.splitlines()[0].startswith("#!"), name)
                self.assertIn("\nset -euo pipefail\n", script, name)
        self.assertIn('timeout --signal=TERM --kill-after=30s {config.pride_timeout_seconds}s', workflow)
        self.assertIn('pridepy stream-files-metadata', workflow)
        self.assertIn('pridepy download-file-by-name', workflow)

    def test_fasterq_branches_absolutize_the_prefetch_path(self):
        # Both the inline default branch and the shared script `cd` into a
        # per-run temp dir before calling fasterq-dump.
        with open(os.path.join(ROOT, "main.oxoflow"), encoding="utf-8") as fin:
            workflow = fin.read()
        self.assertIn('sra_dir="$PWD/$sra_dir"', workflow)
        self.assertIn('fastq_dir="$PWD/$fastq_dir"', workflow)
        with open(os.path.join(SCRIPTS, "sra_fastq_sratools_runs.sh"), encoding="utf-8") as fin:
            script = fin.read()
        self.assertIn('sra_dir="$PWD/$sra_dir"', script)
        self.assertIn('fastq_dir="$PWD/$fastq_dir"', script)


class OwnershipTest(unittest.TestCase):
    def write_runinfo(self, tmp, name, rows):
        path = os.path.join(tmp, name)
        write_tsv(path, rows)
        return path

    def test_overlapping_experiment_and_run_are_deduped(self):
        row = run_row()
        with tempfile.TemporaryDirectory() as tmp:
            metadata = os.path.join(tmp, "metadata")
            os.makedirs(metadata)
            self.write_runinfo(metadata, "SRX1.runinfo_ftp.tsv", [row])
            # A run id resolves to its experiment, so its table repeats the row.
            self.write_runinfo(metadata, "SRR1.runinfo_ftp.tsv", [row])
            ids = os.path.join(tmp, "sra_ids.txt")
            with open(ids, "w") as fout:
                fout.write("SRX1\nSRR1\n")
            owners = os.path.join(tmp, "run_owner.tsv")
            subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "run_ownership.py"), ids, metadata, owners],
                check=True,
            )
            with open(owners) as fin:
                self.assertEqual(
                    fin.read().splitlines(),
                    ["run_accession\towner_sample", "SRR1\tSRX1"],
                )

            # The first id owns the run; the later overlapping id owns nothing.
            for sample, expected_rows in (("SRX1", 1), ("SRR1", 0)):
                owned = os.path.join(tmp, sample + ".owned.tsv")
                subprocess.run(
                    [
                        sys.executable,
                        os.path.join(SCRIPTS, "apply_ownership.py"),
                        os.path.join(metadata, sample + ".runinfo_ftp.tsv"),
                        sample,
                        owners,
                        owned,
                    ],
                    check=True,
                )
                with open(owned) as fin:
                    self.assertEqual(len(fin.read().splitlines()), 1 + expected_rows)

                sheet = os.path.join(tmp, sample + ".samplesheet.csv")
                maps = os.path.join(tmp, sample + ".mappings.csv")
                subprocess.run(
                    [
                        sys.executable,
                        os.path.join(SCRIPTS, "sra_to_samplesheet.py"),
                        owned,
                        sheet,
                        maps,
                        os.path.join(tmp, "results"),
                        "",
                        "auto",
                        "experiment_accession",
                        "ftp",
                        "",
                        "false",
                    ],
                    check=True,
                )
                with open(sheet) as fin:
                    # header + one data row for the owner, a zero-byte file for
                    # the fully shadowed id
                    self.assertEqual(
                        len(fin.read().splitlines()), 2 if expected_rows else 0
                    )

    def test_first_id_in_the_manifest_wins(self):
        row = run_row()
        with tempfile.TemporaryDirectory() as tmp:
            metadata = os.path.join(tmp, "metadata")
            os.makedirs(metadata)
            self.write_runinfo(metadata, "SRX1.runinfo_ftp.tsv", [row])
            self.write_runinfo(metadata, "SRR1.runinfo_ftp.tsv", [row])
            ids = os.path.join(tmp, "sra_ids.txt")
            with open(ids, "w") as fout:
                fout.write("SRR1\nSRX1\n")
            owners = os.path.join(tmp, "run_owner.tsv")
            subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "run_ownership.py"), ids, metadata, owners],
                check=True,
            )
            with open(owners) as fin:
                self.assertEqual(fin.read().splitlines()[-1], "SRR1\tSRR1")


class ShellHelpersTest(unittest.TestCase):
    def test_sample_name_prefix_reads_the_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            mapping = os.path.join(tmp, "sample_names.tsv")
            with open(mapping, "w") as fout:
                fout.write("run_accession\tsample_name\tsample_label\n")
                fout.write("SRR1\tSRR1_liver\tliver\n")
                fout.write("SRR10\tSRR10_other\tother\n")
            command = (
                'set -euo pipefail; '
                'source scripts/sample_name_prefix.sh; '
                'sample_name_prefix SRR1 SRX1_SRR1 "' + mapping + '"'
            )
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True, check=True
            )
            self.assertEqual(result.stdout.strip(), "SRR1_liver")
            # A run absent from the mapping must fall back, not abort under
            # `set -euo pipefail` (grep exits 1 on no match).
            command = (
                'set -euo pipefail; source scripts/sample_name_prefix.sh; '
                'sample_name_prefix SERR_NOT_IN_MAP SRX1_SRR1 "' + mapping + '"'
            )
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True, check=True
            )
            self.assertEqual(result.stdout.strip(), "SRX1_SRR1")
            # No mapping (--sample_names unset): keep the meta.id prefix
            command = (
                'set -euo pipefail; source scripts/sample_name_prefix.sh; '
                'sample_name_prefix SRR1 SRX1_SRR1 ""'
            )
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True, check=True
            )
            self.assertEqual(result.stdout.strip(), "SRX1_SRR1")

    def stub_vdb_config(self, tmp, body):
        bin_dir = os.path.join(tmp, "bin")
        os.makedirs(bin_dir)
        stub = os.path.join(bin_dir, "vdb-config")
        with open(stub, "w") as fout:
            fout.write("#!/usr/bin/env bash\n" + body)
        os.chmod(stub, 0o755)
        return dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])

    def test_field_of_treats_absent_columns_as_empty(self):
        command = (
            'set -euo pipefail; '
            'header=$(printf "id\\tfastq_1\\tsingle_end"); '
            'source scripts/runinfo_columns.sh; '
            'c=$(col_of fastq_aspera); '
            'printf "[%s]\\n" "$(field_of \'SRX1_SRR1\\tftp://a\\tfalse\' "$c")"'
        )
        result = subprocess.run(
            ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[]")

    def test_fasterq_runs_from_an_absolute_prefetch_path(self):
        # fasterq-dump runs in a per-run temp dir; a relative out_dir must not
        # leak into the prefetch path after the subshell `cd`.
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            sra_run = os.path.join(tmp, "results", "ngs", "sra", "SRX1", "SRR1")
            os.makedirs(sra_run)
            with open(os.path.join(sra_run, "SRR1.sra"), "w") as fout:
                fout.write("x")
            tsv = os.path.join(tmp, "results", "ngs", "metadata", "SRX1.runinfo_ftp.tsv")
            os.makedirs(os.path.dirname(tsv))
            write_tsv(tsv, [run_row()])

            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            record = os.path.join(tmp, "fasterq.tsv")
            fasterq = os.path.join(bin_dir, "fasterq-dump")
            with open(fasterq, "w") as fout:
                fout.write(
                    "#!/usr/bin/env bash\n"
                    'out=""\n'
                    'prev=""\n'
                    'for arg in "$@"; do\n'
                    '  if [ "$prev" = "--outfile" ]; then out="$arg"; fi\n'
                    '  prev="$arg"\n'
                    'done\n'
                    'printf "%s\\n" "${@: -1}" > "$RECORD"\n'
                    'prefix="${out%.fastq}"\n'
                    'printf "x" > "$out"\n'
                    'printf "x" > "${prefix}_1.fastq"\n'
                    'printf "x" > "${prefix}_2.fastq"\n'
                )
            os.chmod(fasterq, 0o755)
            pigz = os.path.join(bin_dir, "pigz")
            with open(pigz, "w") as fout:
                fout.write(
                    "#!/usr/bin/env bash\n"
                    'for arg in "$@"; do\n'
                    '  case "$arg" in\n'
                    '    --*|[0-9]*) continue ;;\n'
                    '  esac\n'
                    '  printf "x" > "$arg.gz"\n'
                    'done\n'
                )
            os.chmod(pigz, 0o755)

            rel = lambda path: os.path.relpath(path, ROOT)
            # A failed attempted leaves the temp dir behind; the retry must
            # not mix its files into the output.
            stale_dir = os.path.join(ROOT, ".fd_SRX1_SRR1")
            os.makedirs(stale_dir, exist_ok=True)
            with open(os.path.join(stale_dir, "stale.fastq"), "w") as fout:
                fout.write("x")
            env = dict(
                os.environ,
                PATH=bin_dir + os.pathsep + os.environ["PATH"],
                RECORD=record,
            )
            manifest = os.path.join(tmp, "results", "ngs", "manifests", "SRX1.sra_fastq_sratools_runs.tsv")
            result = subprocess.run(
                [
                    "bash",
                    os.path.join(SCRIPTS, "sra_fastq_sratools_runs.sh"),
                    "--threads",
                    "2",
                    "--manifest",
                    rel(manifest),
                    rel(tsv),
                    rel(os.path.dirname(sra_run)),
                    rel(os.path.join(tmp, "results", "ngs", "fastq")),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(record) as fin:
                last_arg = fin.read().strip()
            self.assertTrue(os.path.isabs(last_arg), last_arg)
            self.assertEqual(
                os.path.realpath(last_arg), os.path.realpath(sra_run)
            )
            # fasterq-dump's --split-files names: <prefix>_1.fastq.gz /
            # <prefix>_2.fastq.gz (no .fastq_1 suffix).
            fastq_dir = os.path.join(tmp, "results", "ngs", "fastq")
            self.assertTrue(os.path.isfile(os.path.join(fastq_dir, "SRX1_SRR1_1.fastq.gz")))
            self.assertTrue(os.path.isfile(os.path.join(fastq_dir, "SRX1_SRR1_2.fastq.gz")))
            self.assertFalse(os.path.exists(os.path.join(fastq_dir, "SRX1_SRR1.fastq_1.fastq.gz")))
            self.assertFalse(os.path.exists(os.path.join(fastq_dir, "stale.fastq.gz")))
            self.assertFalse(os.path.exists(stale_dir))
            with open(manifest, encoding="utf-8") as fin:
                rows = fin.read().splitlines()
            self.assertEqual(rows[0], "# fetchngs download manifest v1")
            self.assertEqual(rows[1], "# sample\tSRX1")
            self.assertEqual(rows[2], "path\tbytes\tintegrity")
            data = [line.split("\t") for line in rows[3:]]
            self.assertEqual(
                data,
                [
                    ["ngs/fastq/SRX1_SRR1_1.fastq.gz", "1", "size"],
                    ["ngs/fastq/SRX1_SRR1_2.fastq.gz", "1", "size"],
                ],
            )
            self.assertEqual(
                [p.name for p in os.listdir(os.path.join(tmp, "results", "ngs", "manifests")) if ".tmp." in p],
                [],
            )

    def test_fasterq_script_requires_positive_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = os.path.join(tmp, "m.tsv")
            base = [
                "bash",
                os.path.join(SCRIPTS, "sra_fastq_sratools_runs.sh"),
                "--manifest",
                manifest,
                "tsv.tsv",
                os.path.join(tmp, "sra"),
                os.path.join(tmp, "fastq"),
            ]
            result = subprocess.run(base, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--threads is required", result.stderr)
            for bad in ("0", "abc", "-1"):
                with self.subTest(threads=bad):
                    result = subprocess.run(
                        base[:2] + ["--threads", bad] + base[2:],
                        cwd=ROOT, capture_output=True, text=True,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("--threads must be a positive integer", result.stderr)
            self.assertFalse(os.path.exists(manifest))

    def test_ftp_fallback_script_handles_missing_fastq_aspera(self):
        md5_x = "9dd4e461268c8034f5c8564e155c67a6"
        header = ["id", "run_accession", "fastq_1", "fastq_2", "md5_1", "md5_2", "single_end"]
        row = {
            "id": "SRX1_SRR1",
            "run_accession": "SRR1",
            "fastq_1": "ftp://example/SRR1_1.fastq.gz",
            "fastq_2": "ftp://example/SRR1_2.fastq.gz",
            "md5_1": md5_x,
            "md5_2": md5_x,
            "single_end": "false",
        }
        with tempfile.TemporaryDirectory() as tmp:
            tsv = os.path.join(tmp, "SRX1.runinfo_ftp.tsv")
            write_tsv(tsv, [row], header)
            out_dir = os.path.join(tmp, "results")
            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            stub = os.path.join(bin_dir, "wget")
            with open(stub, "w") as fout:
                fout.write(
                    "#!/usr/bin/env bash\n"
                    "out=''\n"
                    "while [ $# -gt 0 ]; do\n"
                    "  case \"$1\" in\n"
                    "    -O) out=\"$2\"; shift 2 ;;\n"
                    "    *) shift ;;\n"
                    "  esac\n"
                    "done\n"
                    "printf 'x' > \"$out\"\n"
                )
            os.chmod(stub, 0o755)
            env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])
            manifest = os.path.join(out_dir, "ngs", "manifests", "SRX1.sra_fastq_ftp_aspera_fallback.tsv")
            result = subprocess.run(
                [
                    "bash",
                    os.path.join(SCRIPTS, "sra_fastq_ftp_aspera_runs.sh"),
                    "--sample",
                    "SRX1",
                    "--manifest",
                    manifest,
                    tsv,
                    out_dir,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            fastq_dir = os.path.join(out_dir, "ngs", "fastq")
            self.assertTrue(os.path.isfile(os.path.join(fastq_dir, "SRX1_SRR1_1.fastq.gz")))
            self.assertTrue(os.path.isfile(os.path.join(fastq_dir, "SRX1_SRR1_2.fastq.gz")))
            self.assertTrue(os.path.isfile(os.path.join(fastq_dir, "md5", "SRX1_SRR1_1.fastq.gz.md5")))
            with open(manifest, encoding="utf-8") as fin:
                rows = fin.read().splitlines()
            self.assertEqual(rows[0], "# fetchngs download manifest v1")
            self.assertEqual(rows[1], "# sample\tSRX1")
            self.assertEqual(rows[2], "path\tbytes\tintegrity")
            self.assertEqual(
                [line.split("\t") for line in rows[3:]],
                [
                    ["ngs/fastq/SRX1_SRR1_1.fastq.gz", "1", "md5:" + md5_x],
                    ["ngs/fastq/SRX1_SRR1_2.fastq.gz", "1", "md5:" + md5_x],
                ],
            )

            # Mutation self-test: the old script called manifest_begin
            # without a sample name, so the header lost the `# sample` row
            # (the generic manifest helper contract expects it).
            script_path = os.path.join(SCRIPTS, "sra_fastq_ftp_aspera_runs.sh")
            with open(script_path, encoding="utf-8") as fin:
                script_text = fin.read()
            old_begin = 'manifest_begin "$manifest" "$sample"\n'
            self.assertIn(old_begin, script_text)
            mutated_script = os.path.join(tmp, "mutated_sra_fastq_ftp_aspera_runs.sh")
            with open(mutated_script, "w", encoding="utf-8") as fout:
                fout.write(script_text.replace(old_begin, 'manifest_begin "$manifest"\n', 1))
            out_dir2 = os.path.join(tmp, "results2")
            manifest2 = os.path.join(out_dir2, "ngs", "manifests", "SRX1.sra_fastq_ftp_aspera_fallback.tsv")
            result = subprocess.run(
                [
                    "bash",
                    mutated_script,
                    "--sample",
                    "SRX1",
                    "--manifest",
                    manifest2,
                    tsv,
                    out_dir2,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with open(manifest2, encoding="utf-8") as fin:
                mutated_rows = fin.read().splitlines()
            self.assertEqual(mutated_rows[:2], [
                "# fetchngs download manifest v1", "path\tbytes\tintegrity"])
            self.assertNotIn("# sample\t", "\n".join(mutated_rows))

    def test_ncbi_settings_creates_one_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.stub_vdb_config(tmp, "exit 1\n")
            command = (
                'source scripts/ncbi_settings.sh; '
                'ncbi_settings "' + tmp + '/ngs/custom"; '
                'printf "%s\\n" "$NCBI_SETTINGS"; cat "$NCBI_SETTINGS"'
            )
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True,
                check=True, env=env,
            )
            lines = result.stdout.splitlines()
            self.assertTrue(lines[0].endswith("user-settings.mkfg"))
            self.assertIn('/LIBS/GUID = "', result.stdout)
            self.assertIn('report_instance_identity = "true"', result.stdout)
            self.assertEqual(
                len([name for name in os.listdir(os.path.join(tmp, "ngs", "custom")) if name.startswith("user-settings")]),
                1,
            )

    def test_ncbi_settings_copies_an_existing_user_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = os.path.join(tmp, "existing.mkfg")
            with open(existing, "w") as fout:
                fout.write('existing-user-setting = "kept"\n')
            env = self.stub_vdb_config(tmp, "printf '\"%s\"\\n' " + repr(existing) + "\n")
            command = (
                'source scripts/ncbi_settings.sh; '
                'ncbi_settings "' + tmp + '/ngs/custom"; '
                'cat "$NCBI_SETTINGS"'
            )
            result = subprocess.run(
                ["bash", "-c", command], cwd=ROOT, capture_output=True, text=True,
                check=True, env=env,
            )
            self.assertEqual(result.stdout, 'existing-user-setting = "kept"\n')


class PrideSelectionTest(unittest.TestCase):
    def test_selects_categories_plus_sdrf(self):
        records = [
            {"fileName": "a.raw", "fileCategory": {"value": "RAW"}},
            {"fileName": "b.mgf", "fileCategory": {"value": "PEAK"}},
            {"fileName": "c.sdrf.tsv", "fileCategory": {"value": "EXPERIMENTAL DESIGN"}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "files.json")
            import json

            with open(path, "w") as fout:
                json.dump(records, fout)
            result = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "pride_files_to_download.py"), path, "RAW"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(result.stdout.splitlines(), ["a.raw", "c.sdrf.tsv"])
            self.assertEqual(result.stderr, "")

    def test_rejects_unknown_category(self):
        records = [{"fileName": "a.raw", "fileCategory": {"value": "RAW"}}]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "files.json")
            import json

            with open(path, "w") as fout:
                json.dump(records, fout)
            result = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "pride_files_to_download.py"), path, "RAW,NOPE"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Invalid option for '--proteomics_file_categories'", result.stderr)

    def test_warns_about_missing_category(self):
        records = [{"fileName": "a.raw", "fileCategory": {"value": "RAW"}}]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "files.json")
            import json

            with open(path, "w") as fout:
                json.dump(records, fout)
            result = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "pride_files_to_download.py"), path, "PEAK"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(result.stdout, "")
            self.assertIn("No files in categories PEAK", result.stderr)
            self.assertIn("Available categories: RAW", result.stderr)


class PrideVerifyTest(unittest.TestCase):
    SCRIPT = os.path.join(SCRIPTS, "pride_verify_files.py")

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, self.SCRIPT, *args],
            capture_output=True,
            text=True,
        )

    def test_metadata_and_download_checks(self):
        import hashlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            meta = os.path.join(tmp, "files.json")
            records = [
                {
                    "fileName": "a.raw",
                    "fileCategory": {"value": "RAW"},
                    "fileSizeBytes": 4,
                    "checksum": hashlib.md5(b"DATA").hexdigest(),
                }
            ]
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            self.assertEqual(self.run_script("--metadata", meta).returncode, 0)

            list_path = os.path.join(tmp, "list.txt")
            with open(list_path, "w", encoding="utf-8") as fout:
                fout.write("a.raw\n")
            stage = os.path.join(tmp, "stage")
            os.makedirs(stage)
            with open(os.path.join(stage, "a.raw"), "wb") as fout:
                fout.write(b"DATA")
            result = self.run_script(meta, list_path, stage)
            self.assertEqual(result.returncode, 0, result.stderr)

            with open(os.path.join(stage, "a.raw"), "wb") as fout:
                fout.write(b"TAMPER")  # also wrong size
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("size mismatch", result.stderr)

            with open(meta, "w", encoding="utf-8") as fout:
                json.dump([{"fileName": "a.raw", "checksum": "0" * 32}], fout)
            with open(os.path.join(stage, "a.raw"), "wb") as fout:
                fout.write(b"DATA")
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksum mismatch", result.stderr)

            with open(meta, "w", encoding="utf-8") as fout:
                fout.write("not json")
            result = self.run_script("--metadata", meta)
            self.assertNotEqual(result.returncode, 0)
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump([{"fileName": "../escape"}], fout)
            result = self.run_script("--metadata", meta)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unsafe fileName", result.stderr)

            # sha1-prefixed legacy PRIDE checksum is also recognised.
            records = [{
                "fileName": "a.raw",
                "checksum": "sha1:" + hashlib.sha1(b"DATA").hexdigest(),
            }]
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            self.assertEqual(self.run_script(meta, list_path, stage).returncode, 0)

    def test_gzip_file_size_uses_uncompressed_metadata_size(self):
        import gzip
        import json

        payload = b"MTD\tmzTab-version\t1.0.0\n" + b"row\t" * 5000
        with tempfile.TemporaryDirectory() as tmp:
            meta = os.path.join(tmp, "files.json")
            list_path = os.path.join(tmp, "list.txt")
            stage = os.path.join(tmp, "stage")
            os.makedirs(stage)
            with open(list_path, "w", encoding="utf-8") as fout:
                fout.write("a.mztab.gz\n")
            gz_path = os.path.join(stage, "a.mztab.gz")
            with gzip.open(gz_path, "wb") as fout:
                fout.write(payload)
            compressed_size = os.path.getsize(gz_path)
            self.assertNotEqual(compressed_size, len(payload))

            records = [{"fileName": "a.mztab.gz",
                        "fileSizeBytes": len(payload)}]
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertEqual(result.returncode, 0, result.stderr)

            # A wrong uncompressed size must still fail closed, naming both
            # compressed and decompressed byte counts.
            records[0]["fileSizeBytes"] = len(payload) + 1
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("size mismatch", result.stderr)
            self.assertIn("decompressed", result.stderr)

            # Accepted gzip size must not skip optional checksum checks.
            records[0]["fileSizeBytes"] = len(payload)
            records[0]["checksum"] = "0" * 32
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksum mismatch", result.stderr)

            # Corrupt gzip content with a mismatched size fails closed.
            records[0].pop("checksum")
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            with open(gz_path, "wb") as fout:
                fout.write(b"\x1f\x8bnot-a-valid-gzip-stream")
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot decompress gzip", result.stderr)

            # Valid gzip whose compressed size matches metadata is accepted
            # (and still integrity-checked by streaming the payload).
            valid_gz = gzip.compress(payload)
            with open(gz_path, "wb") as fout:
                fout.write(valid_gz)
            records[0]["fileSizeBytes"] = len(valid_gz)
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertEqual(result.returncode, 0, result.stderr)

            # A bit-flipped deflate payload after a valid gzip header raises
            # zlib.error; it must map to the explicit fail-closed diagnostic
            # even when the compressed on-disk size equals the metadata value
            # (equal-size gzip files are still streamed to EOF, never skipped).
            corrupt_payload = bytearray(valid_gz)
            corrupt_payload[12] ^= 0xFF
            with open(gz_path, "wb") as fout:
                fout.write(corrupt_payload)
            records[0]["fileSizeBytes"] = len(corrupt_payload)
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot decompress gzip", result.stderr)

            # Truncated and trailing-garbage equal-size gzip streams also fail
            # closed (the manifest/verify step always reads the full stream).
            for corrupt_equal_size in (valid_gz[:-8], valid_gz + b"GARBAGE"):
                with open(gz_path, "wb") as fout:
                    fout.write(corrupt_equal_size)
                records[0]["fileSizeBytes"] = len(corrupt_equal_size)
                with open(meta, "w", encoding="utf-8") as fout:
                    json.dump(records, fout)
                result = self.run_script(meta, list_path, stage)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("cannot decompress gzip", result.stderr)

            # Decompression stops early when the stream already exceeds the
            # metadata byte count instead of reading an unbounded stream.
            with open(gz_path, "wb") as fout:
                fout.write(valid_gz)
            records[0]["fileSizeBytes"] = len(payload) - 1
            with open(meta, "w", encoding="utf-8") as fout:
                json.dump(records, fout)
            result = self.run_script(meta, list_path, stage)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("exceeds metadata", result.stderr)


if __name__ == "__main__":
    unittest.main()
