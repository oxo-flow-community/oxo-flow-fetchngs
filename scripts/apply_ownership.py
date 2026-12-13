#!/usr/bin/env python3
"""Keep only the runinfo rows this input id owns.

Pairs with run_ownership.py: overlapping input ids (e.g. an experiment and one
of its runs) each produce the same ENA run rows; the owner map assigns every
run to the first selected id, and this filter writes a per-id runinfo table
containing only that id's rows. Downstream download/samplesheet rules consume
the filtered table, so a run is downloaded and samplesheeted exactly once
(upstream `.unique()`).

Usage: apply_ownership.py <RUNINFO_IN> <SAMPLE_ID> <OWNER_MAP> <RUNINFO_OUT>
"""

import csv
import os
import sys


def read_owners(path):
    with open(path, newline="") as fin:
        reader = csv.DictReader(fin, delimiter="\t")
        if not reader.fieldnames or "run_accession" not in reader.fieldnames or "owner_sample" not in reader.fieldnames:
            sys.exit("ERROR: owner map {} lacks run_accession/owner_sample columns".format(path))
        return {row["run_accession"]: row["owner_sample"] for row in reader}


def main():
    if len(sys.argv) != 5:
        sys.exit("usage: apply_ownership.py <RUNINFO_IN> <SAMPLE_ID> <OWNER_MAP> <RUNINFO_OUT>")
    runinfo_in, sample, owner_map, runinfo_out = sys.argv[1:5]

    owners = read_owners(owner_map)
    with open(runinfo_in, newline="") as fin:
        reader = csv.DictReader(fin, delimiter="\t")
        if not reader.fieldnames:
            sys.exit("ERROR: {} has no header".format(runinfo_in))
        header = list(reader.fieldnames)
        rows = []
        for row in reader:
            run = (row.get("run_accession") or "").strip()
            owner = owners.get(run)
            if owner is None:
                sys.exit("ERROR: run {} from {} is missing from the ownership map".format(run, runinfo_in))
            if owner == sample:
                rows.append(row)

    parent = os.path.dirname(runinfo_out)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(runinfo_out, "w", newline="", encoding="utf-8") as fout:
        writer = csv.DictWriter(fout, fieldnames=header, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    sys.exit(main())
