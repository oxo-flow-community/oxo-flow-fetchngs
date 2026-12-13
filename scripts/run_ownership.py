#!/usr/bin/env python3
"""Assign every run to the first selected id that resolves it.

nf-core/fetchngs 2.0.0 deduplicates the resolved run metadata channel with
`.unique()`, so an experiment id and one of its run ids (or two overlapping
study/experiment ids) contribute each run exactly once. The oxo-flow port
fetches metadata per input id; this script reproduces the dedup by assigning
each run_accession to the first id in the selected-id manifest and writing the
mapping consumed by apply_ownership.py.

Usage: run_ownership.py <SRA_IDS> <METADATA_DIR> <OWNER_MAP_OUT>
"""

import csv
import os
import sys


def read_ids(path):
    with open(path, "r", encoding="utf-8") as fin:
        return [line.strip() for line in fin if line.strip()]


def main():
    if len(sys.argv) != 4:
        sys.exit("usage: run_ownership.py <SRA_IDS> <METADATA_DIR> <OWNER_MAP_OUT>")
    ids_path, metadata_dir, out_path = sys.argv[1:4]

    owners = {}
    for sample in read_ids(ids_path):
        runinfo = os.path.join(metadata_dir, "{}.runinfo_ftp.tsv".format(sample))
        if not os.path.isfile(runinfo):
            sys.exit("ERROR: expected runinfo file {} was not produced".format(runinfo))
        with open(runinfo, newline="") as fin:
            for row in csv.DictReader(fin, delimiter="\t"):
                run = (row.get("run_accession") or "").strip()
                if not run:
                    sys.exit("ERROR: {} contains a row without run_accession".format(runinfo))
                owners.setdefault(run, sample)

    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as fout:
        writer = csv.writer(fout, delimiter="\t", lineterminator="\n")
        writer.writerow(["run_accession", "owner_sample"])
        for run in sorted(owners):
            writer.writerow([run, owners[run]])


if __name__ == "__main__":
    sys.exit(main())
