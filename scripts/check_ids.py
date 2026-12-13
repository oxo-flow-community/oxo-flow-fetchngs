#!/usr/bin/env python3
"""oxo-flow port of the nf-core/fetchngs input-id validation.

Validates every identifier in FILE_IN against the upstream SRA / ENA / DDBJ /
GEO / PRIDE accession patterns and writes:

- INPUT_OUT: the stripped, deduplicated ids of the current sample selection
  (the engine's `config.samples_list` via `--selected`), in selection order;
- SRA_OUT / PRIDE_OUT: the same ids split by source. The split list drives
  the aggregate rules: a PRIDE id is never expected to produce a sequencing
  samplesheet, and a `--samples` subset never pulls in stale per-id outputs.

FILE_IN is still validated in full (upstream validates the whole input file
at pipeline start); the selected sample list is the effective channel, so a
`--samples @sheet.tsv` override does not need to rewrite the fixture file.

In 1.12.0 this was the `isSraId` Groovy check of PIPELINE_INITIALISATION;
in 1.13.0 upstream moved the input validation into the input schema
(assets/schema_input.json, checked via the nf-schema plugin's
`samplesheetToList`), and oxo-flow has no such plugin — so this rule stays
as the port-side enforcement point for the upstream schema patterns. 2.0.0
adds PRIDE project ids (`PXD` + at least six digits) to the schema.

Usage: check_ids.py <FILE_IN> <INPUT_OUT> <SRA_OUT> <PRIDE_OUT> \
       [--selected CSV]
"""

import argparse
import os
import re
import sys

# 2.0.0 assets/schema_input.json items.anyOf patterns
SRA_PATTERN = re.compile(r"^(((SR|ER|DR)[APRSX])|(SAM(N|EA|D))|(PRJ(NA|EB|DB))|(GS[EM]))(\d+)$")
PRIDE_PATTERN = re.compile(r"^PXD\d{6,}$")
ID_ERROR = (
    "Please provide one valid SRA, ENA, DDBJ, GEO or PRIDE identifier per "
    "line, with no header or other columns"
)
# Upstream sraCheckENAMetadataFields: the minimal fields needed to download
# FastQ files and build the samplesheet. `sra_ids_to_runinfo.py` additionally
# requires run_accession.
REQUIRED_ENA_FIELDS = [
    "run_accession",
    "experiment_accession",
    "library_layout",
    "fastq_ftp",
    "fastq_md5",
]


def is_valid_id(db_id):
    return bool(SRA_PATTERN.match(db_id) or PRIDE_PATTERN.match(db_id))


def write_ids(path, ids):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w") as fout:
        if ids:
            fout.write("\n".join(ids) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file_in", help="ids file, one accession per line")
    parser.add_argument("input_out", help="deduplicated ids in input order")
    parser.add_argument("sra_out", help="selected SRA/ENA/DDBJ/GEO ids")
    parser.add_argument("pride_out", help="selected PRIDE project ids")
    parser.add_argument(
        "--selected",
        default=None,
        help="comma-separated selected sample names (engine samples_list); "
        "absent = every id in the file",
    )
    parser.add_argument(
        "--ena-metadata-fields",
        default="",
        help="custom ENA metadata field list; must include the minimal fields",
    )
    args = parser.parse_args()

    if args.ena_metadata_fields:
        fields = {field.strip().lower() for field in args.ena_metadata_fields.split(",")}
        missing = [field for field in REQUIRED_ENA_FIELDS if field not in fields]
        if missing:
            sys.exit(
                "Invalid option: '{}'. Minimally required fields for "
                "'--ena_metadata_fields': '{}'".format(
                    args.ena_metadata_fields, ",".join(REQUIRED_ENA_FIELDS)
                )
            )

    ids = []
    seen = set()
    invalid = []
    with open(args.file_in, "r", encoding="utf-8-sig") as fin:
        for line in fin:
            db_id = line.strip()
            if not db_id:
                continue
            if is_valid_id(db_id):
                if db_id not in seen:
                    seen.add(db_id)
                    ids.append(db_id)
            else:
                invalid.append(db_id)

    if not ids:
        sys.exit("Ids provided via --input not recognised. " + ID_ERROR)
    if invalid:
        sys.exit(
            "Invalid identifier(s) provided via --input: {}\n{}".format(
                ", ".join(invalid), ID_ERROR
            )
        )

    if args.selected is None:
        effective = ids
    else:
        effective = []
        seen_selected = set()
        invalid_selected = []
        for name in args.selected.split(","):
            name = name.strip()
            if not name or name in seen_selected:
                continue
            seen_selected.add(name)
            if is_valid_id(name):
                effective.append(name)
            else:
                invalid_selected.append(name)
        if invalid_selected:
            sys.exit(
                "Invalid identifier(s) in the sample selection: {}\n{}".format(
                    ", ".join(invalid_selected), ID_ERROR
                )
            )

    sra_ids = [db_id for db_id in effective if SRA_PATTERN.match(db_id)]
    pride_ids = [db_id for db_id in effective if PRIDE_PATTERN.match(db_id)]

    write_ids(args.input_out, effective)
    write_ids(args.sra_out, sra_ids)
    write_ids(args.pride_out, pride_ids)


if __name__ == "__main__":
    sys.exit(main())
