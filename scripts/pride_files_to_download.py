#!/usr/bin/env python3
"""Select the PRIDE project files to download (nf-core/fetchngs 2.0.0).

Port of the `filesToDownload` / `categoryOf` helpers of
subworkflows/local/pride_fetch/main.nf: the files of the requested
categories plus the SDRF file describing the experimental design (category
"EXPERIMENTAL DESIGN"), which upstream always downloads when present.
Requested categories that the project does not list are reported as a
warning with the categories it does have.

Usage: pride_files_to_download.py <FILES_JSON> <CATEGORIES>
"""

import json
import sys

ALLOWED_CATEGORIES = {
    "RAW",
    "PEAK",
    "SEARCH",
    "RESULT",
    "SPECTRUM_LIBRARY",
    "OTHER",
    "FASTA",
}


def category_of(record):
    """Return a PRIDE file record's category, e.g. 'RAW'."""
    category = record.get("fileCategory") or {}
    return category.get("value", "")


def select(records, categories):
    """Return [(file_name, category)] for the requested categories plus the SDRF."""
    wanted = [category.strip() for category in categories.split(",") if category.strip()]
    invalid = [category for category in wanted if category not in ALLOWED_CATEGORIES]
    if invalid:
        raise ValueError(
            "Invalid option for '--proteomics_file_categories': {}. Valid options: {}".format(
                ", ".join(invalid), ", ".join(sorted(ALLOWED_CATEGORIES))
            )
        )
    selected = [record for record in records if category_of(record) in wanted]
    available = sorted({category_of(record) for record in records})
    missing = [category for category in wanted if category not in available]
    if missing:
        print(
            "WARNING: No files in categories {} for this PRIDE project. "
            "Available categories: {}".format(", ".join(missing), ", ".join(available)),
            file=sys.stderr,
        )
    sdrf = [record for record in records if category_of(record) == "EXPERIMENTAL DESIGN"]
    return [(record["fileName"], category_of(record)) for record in selected + sdrf]


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: pride_files_to_download.py <FILES_JSON> <CATEGORIES>")
    json_path, categories = sys.argv[1], sys.argv[2]
    try:
        with open(json_path, "r", encoding="utf-8") as fin:
            records = json.load(fin)
    except (OSError, ValueError) as error:
        sys.exit("ERROR: cannot read PRIDE file metadata {}: {}".format(json_path, error))
    if not isinstance(records, list):
        sys.exit("ERROR: PRIDE file metadata {} is not a list".format(json_path))
    try:
        selected = select(records, categories)
    except ValueError as error:
        sys.exit("ERROR: {}".format(error))
    for file_name, _category in selected:
        print(file_name)


if __name__ == "__main__":
    sys.exit(main())
