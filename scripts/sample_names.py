#!/usr/bin/env python3
"""oxo-flow port of `--sample_names` (nf-core/fetchngs 2.0.0).

Upstream implements the feature in the SRA_FETCH_FASTQ subworkflow and the
pipeline initialisation functions (both nf-core/fetchngs 2.0.0). This script
carries the same logic:

1. Validate the CSV/TSV (`accession`, `name`, optional `sample`) against the
   upstream assets/schema_sample_names.json patterns.
2. Look up GEO samples and NCBI organisms with `sra_ncbi_lookup.py` when the
   file needs it (GSM rows or `geo_*` / `ncbi_*` template fields).
3. Resolve every run's file name (`name`) and samplesheet sample (`sample`)
   with the upstream matching rules: run > experiment > sample > study, with
   the most specific row winning, fallback chains (`{a|b}`), collision and
   shared-sample checks.
4. Write `ngs/samplesheet/sample_names_report.tsv` and a run mapping
   (`run_accession`, `sample_name`, `sample_label`, lookup columns) that the
   download and samplesheet rules read. Problems stop the run before any
   FastQ file is downloaded (the download rules depend on this rule and the
   run mapping is only usable when this rule succeeds).

Usage: sample_names.py --sample-names FILE --out-dir DIR \
       [--download-method METHOD] [--ena-metadata-fields FIELDS] \
       RUNINFO_FTP_TSV [RUNINFO_FTP_TSV ...]
"""

import argparse
import csv
import os
import re
import sys
from pathlib import Path

NCBI_LOOKUP_FIELDS = [
    "geo_status",
    "geo_sample",
    "geo_series",
    "geo_title",
    "geo_organism",
    "ncbi_scientific_name",
]
NULL_TERMS = {"not applicable", "not collected", "not provided", "missing", "restricted access"}
FORBIDDEN_FIELDS = {
    "id",
    "fastq_1",
    "fastq_2",
    "md5_1",
    "md5_2",
    "single_end",
    "sample_name",
    "sample_label",
}
KEY_LEVELS = [
    {"pattern": re.compile(r"^[SED]RR\d+$"), "level": "run", "rank": 1, "column": "run_accession"},
    {
        "pattern": re.compile(r"^[SED]RX\d+$"),
        "level": "experiment",
        "rank": 2,
        "column": "experiment_accession",
    },
    {
        "pattern": re.compile(r"^SAM(N|EA|D)\d+$"),
        "level": "sample",
        "rank": 3,
        "column": "sample_accession",
    },
    {
        "pattern": re.compile(r"^[SED]RS\d+$"),
        "level": "sample",
        "rank": 3,
        "column": "secondary_sample_accession",
    },
    {"pattern": re.compile(r"^GSM\d+$"), "level": "sample", "rank": 3, "column": "geo_sample"},
    {
        "pattern": re.compile(r"^PRJ(NA|EB|DB)\d+$"),
        "level": "study",
        "rank": 4,
        "column": "study_accession",
    },
    {
        "pattern": re.compile(r"^[SED]RP\d+$"),
        "level": "study",
        "rank": 4,
        "column": "secondary_study_accession",
    },
]
ACCESSION_PATTERN = re.compile(
    r"^((SR|ER|DR)[RXSP]|SAM(N|EA|D)|PRJ(NA|EB|DB)|GSM)\d+$"
)
ACCESSORY_PATTERN = re.compile(
    r"^(?:[A-Za-z0-9]|\{[a-z0-9_]+(?:\|[a-z0-9_]+)*\})"
    r"(?:[A-Za-z0-9_-]|\{[a-z0-9_]+(?:\|[a-z0-9_]+)*\})*$"
)
TEMPLATE_PATTERN = re.compile(r"\{([a-z0-9_|]+)\}")
REPORT_COLUMNS = [
    "run_accession",
    "experiment_accession",
    "key",
    "level",
    "name_template",
    "name",
    "sample",
    "status",
    "message",
]


class SampleNamesError(Exception):
    """Invalid --sample_names input or a naming problem that stops the run."""


def template_fields(template):
    """Metadata fields named in a template, fallback chains split."""
    if not template:
        return []
    fields = []
    for match in TEMPLATE_PATTERN.finditer(template):
        for field in match.group(1).split("|"):
            if field not in fields:
                fields.append(field)
    return fields


def sample_name_value(value):
    """Clean one metadata value for use in a name."""
    text = "" if value is None else str(value).strip()
    if text.lower() in NULL_TERMS:
        return ""
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", text)
    text = re.sub(r"_+", "_", text)
    return re.sub(r"^[_-]+|[_-]+$", "", text)


def default_sample(meta):
    """The sample of a run without a sample template: its experiment accession."""
    parts = meta["id"].split("_")
    return "_".join(parts[:-1]) if len(parts) > 1 else meta["id"]


def fill_template(meta, template):
    """Fill a template for one run: [text, errors, fields that had several values]."""
    errors = []
    multi = []

    def replace(match):
        fields = match.group(1).split("|")
        hit = None
        for field in fields:
            if sample_name_value(meta.get(field)):
                hit = field
                break
        if hit is None:
            errors.append(
                "{{{}}} are all empty".format(match.group(1))
                if len(fields) > 1
                else "{{{}}} is empty".format(match.group(1))
            )
            return ""
        if ";" in str(meta.get(hit)):
            multi.append(hit)
        return sample_name_value(meta.get(hit))

    text = TEMPLATE_PATTERN.sub(replace, template)
    return text, errors, sorted(set(multi))


def parse_sample_names(path):
    """Read and validate the --sample_names CSV/TSV."""
    if not os.path.isfile(path):
        raise SampleNamesError("--sample_names file not found: {}".format(path))
    delimiter = "\t" if path.lower().endswith(".tsv") else ","
    with open(path, newline="", encoding="utf-8-sig") as fin:
        reader = csv.DictReader(fin, delimiter=delimiter)
        header = [(name or "").strip().lower() for name in (reader.fieldnames or [])]
        missing = [column for column in ("accession", "name") if column not in header]
        if missing:
            raise SampleNamesError(
                "sample_names file {} is missing the columns: {}".format(path, ", ".join(missing))
            )
        reader.fieldnames = header
        raw_rows = list(reader)
    if not raw_rows:
        raise SampleNamesError("sample_names file {} has no rows".format(path))

    rows = []
    seen = {}
    errors = []
    for index, raw in enumerate(raw_rows, start=1):
        accession = (raw.get("accession") or "").strip()
        name = (raw.get("name") or "").strip()
        sample = (raw.get("sample") or "").strip() or None
        if not ACCESSION_PATTERN.match(accession):
            errors.append(
                "Entry {}: Error for field 'accession' ({})".format(index, accession)
            )
        if not ACCESSORY_PATTERN.match(name):
            errors.append("Entry {}: Error for field 'name' ({})".format(index, name))
        if sample is not None and not ACCESSORY_PATTERN.match(sample):
            errors.append("Entry {}: Error for field 'sample' ({})".format(index, sample))
        if accession:
            seen[accession] = seen.get(accession, 0) + 1
        rows.append({"accession": accession, "name": name, "sample": sample})
    duplicates = sorted(accession for accession, count in seen.items() if count > 1)
    if duplicates:
        errors.append(
            "Detected duplicate entries: [{}]".format(
                ", ".join("accession:{}".format(accession) for accession in duplicates)
            )
        )
    if errors:
        raise SampleNamesError("\n".join(errors))
    return rows


def check_sample_names(rows, download_method, ena_metadata_fields):
    """Check --sample_names against the other parameters (startup checks)."""
    if rows and download_method == "fastq-dl":
        raise SampleNamesError(
            "'--sample_names' is not available with '--download_method fastq-dl'; "
            "use 'ftp', 'aspera' or 'sratools'."
        )
    if rows and ena_metadata_fields:
        fields = {field.strip().lower() for field in ena_metadata_fields.split(",")}
        unknown = []
        for row in rows:
            for field in template_fields(row["name"]) + template_fields(row["sample"]):
                if field not in fields and field not in NCBI_LOOKUP_FIELDS and field not in unknown:
                    unknown.append(field)
        if unknown:
            raise SampleNamesError(
                "'--sample_names' uses fields that are not in '--ena_metadata_fields': "
                + ", ".join(unknown)
            )


def sample_names_need_ncbi(rows):
    """True when --sample_names needs the NCBI GEO lookup."""
    for row in rows:
        if row["accession"].startswith("GSM"):
            return True
        for field in template_fields(row["name"]) + template_fields(row["sample"]):
            if field in NCBI_LOOKUP_FIELDS:
                return True
    return False


def read_runinfo(paths):
    """Read the per-id runinfo_ftp tables into upstream-shaped meta dicts.

    Duplicate runs (two input ids expanding to the same experiment) are
    collapsed, matching upstream's `ch_sra_metadata.unique()`.
    """
    metas = []
    seen = set()
    for path in paths:
        with open(path, newline="") as fin:
            for row in csv.DictReader(fin, delimiter="\t"):
                if row.get("run_accession") in seen:
                    continue
                seen.add(row.get("run_accession"))
                meta = dict(row)
                meta["single_end"] = str(meta.get("single_end", "")).lower() == "true"
                metas.append(meta)
    return sorted(metas, key=lambda meta: meta["run_accession"])


def row_problems(keyed, enriched, available):
    """Problems with the rows that do not depend on a single run."""
    problems = []
    fields = []
    for row in keyed:
        for field in template_fields(row["name"]) + template_fields(row["sample"]):
            if field not in fields:
                fields.append(field)
    for field in fields:
        if field in FORBIDDEN_FIELDS:
            problems.append("{{{}}} cannot be used in a name".format(field))
        elif enriched and field not in available:
            problems.append(
                "{{{}}} is not in the metadata; add it to --ena_metadata_fields".format(field)
            )
    columns = []
    for row in keyed:
        column = row["key"]["column"]
        if column not in columns:
            columns.append(column)
    for column in columns:
        if enriched and column not in available:
            accessions = [row["accession"] for row in keyed if row["key"]["column"] == column]
            problems.append(
                "{}: needs {} in --ena_metadata_fields".format(", ".join(accessions), column)
            )
    return problems


def geo_problems(meta):
    """GEO problems of one run whose name depends on GEO."""
    status = meta.get("geo_status", "")
    if status == "multiple_gsm":
        return [
            "GEO links {} to {}".format(
                meta.get("experiment_accession", ""),
                str(meta.get("geo_sample", "")).replace(";", " and "),
            )
        ]
    if status == "link_mismatch":
        return [
            "the GEO record of {} does not list {}".format(
                meta.get("geo_sample", ""), meta.get("experiment_accession", "")
            )
        ]
    if status == "gsm_not_found":
        return ["NCBI names {} for this run but GEO returned no record".format(meta.get("geo_sample", ""))]
    if status == "not_in_ncbi":
        return ["NCBI returned no record for this run"]
    if status == "not_in_geo" and re.search(r"\bGSM\d+\b", meta.get("experiment_title") or ""):
        return ["experiment_title names a GSM but GEO returned none"]
    return []


def sample_name_collisions(named):
    """Runs that would write the same file, case-insensitive: {run: message}."""
    files = {}
    for meta in named:
        stem = meta.get("sample_name") or meta["id"]
        suffixes = (
            [".fastq.gz"]
            if meta.get("single_end")
            else ["_1.fastq.gz", "_2.fastq.gz", "_3.fastq.gz", "_4.fastq.gz"]
        )
        for suffix in suffixes:
            file_name = "{}{}".format(stem, suffix).lower()
            runs = files.setdefault(file_name, [])
            if meta["run_accession"] not in runs:
                runs.append(meta["run_accession"])
    colliding = {}
    for file_name, runs in files.items():
        if len(runs) < 2:
            continue
        for run in runs:
            if run not in colliding:
                colliding[run] = "{} would all write {}".format(", ".join(runs), file_name)
    return colliding


def group_checks(named, custom):
    """Checks of runs that share a sample: [problems, warnings]."""
    problems = []
    warnings = []
    groups = {}
    for meta in named:
        groups.setdefault(meta.get("sample_label") or default_sample(meta), []).append(meta)
    for sample, group in groups.items():
        if not any(meta["run_accession"] in custom for meta in group):
            continue
        strategies = []
        for meta in group:
            value = meta.get("library_strategy")
            if value and value not in strategies:
                strategies.append(value)
        if len(strategies) > 1:
            problems.append("sample {} has {} runs".format(sample, " and ".join(strategies)))
        if len({meta.get("single_end") for meta in group}) > 1:
            problems.append("sample {} mixes single-end and paired-end runs".format(sample))
        biosamples = []
        for meta in group:
            value = meta.get("sample_accession")
            if value and value not in biosamples:
                biosamples.append(value)
        if len(biosamples) > 1:
            warnings.append("sample {} groups {}".format(sample, ", ".join(biosamples)))
    experiments = {}
    for meta in named:
        experiments.setdefault(meta.get("experiment_accession", ""), []).append(meta)
    for experiment, group in experiments.items():
        samples = []
        for meta in group:
            label = meta.get("sample_label") or default_sample(meta)
            if label not in samples:
                samples.append(label)
        if len(samples) > 1:
            warnings.append("{}: {} runs in {} samples".format(experiment, len(group), len(samples)))
    return problems, warnings


def resolve_sample_names(metas, rows, lookup_rows):
    """Name the runs from --sample_names: [metas, report text, problems, warnings]."""
    problems = []
    warnings = []
    run_entries = []
    extra_entries = []

    lookup = {row["run_accession"]: row for row in lookup_rows}
    lookup_fields = NCBI_LOOKUP_FIELDS if lookup_rows else []
    enriched = []
    # Upstream: metas.sort(false) { meta -> meta.run_accession }
    metas = sorted(metas, key=lambda meta: meta["run_accession"])
    for meta in metas:
        extra = dict(meta)
        for field in lookup_fields:
            extra[field] = (lookup.get(meta["run_accession"]) or {}).get(field, "")
        enriched.append(extra)
    available = set()
    for meta in enriched:
        available.update(meta.keys())

    keyed = []
    for row in rows:
        key = None
        for level in KEY_LEVELS:
            if level["pattern"].match(row["accession"]):
                key = level
                break
        if key is None:
            raise SampleNamesError(
                "{} is not a run, experiment, sample or study accession".format(row["accession"])
            )
        keyed.append({**row, "key": key})

    global_problems = row_problems(keyed, enriched, available)
    has_gsm_keys = any(row["key"]["column"] == "geo_sample" for row in keyed)

    indexes = {}
    for row in keyed:
        column = row["key"]["column"]
        if column in indexes:
            continue
        grouped = {}
        for meta in enriched:
            value = "" if meta.get(column) is None else str(meta.get(column))
            grouped.setdefault(value, []).append(meta)
        indexes[column] = grouped
    matches = {}
    for row in keyed:
        matches[row["accession"]] = indexes[row["key"]["column"]].get(row["accession"], [])
    for row in keyed:
        if not matches[row["accession"]]:
            global_problems.append("{} matched no run".format(row["accession"]))
            extra_entries.append(
                {
                    "key": row["accession"],
                    "level": row["key"]["level"],
                    "name_template": row["name"],
                    "status": "problem",
                    "message": "matched no run",
                }
            )

    candidates = {}
    for row in keyed:
        for meta in matches[row["accession"]]:
            candidates.setdefault(meta["run_accession"], []).append(row)

    used = set()
    custom = set()
    named = []
    for meta in enriched:
        run = meta["run_accession"]
        options = candidates.get(run, [])
        entry = {
            "run_accession": run,
            "experiment_accession": meta.get("experiment_accession", ""),
            "status": "default",
        }
        run_problems = []
        winner = None
        name = ""
        sample = default_sample(meta)
        if options:
            best = min(row["key"]["rank"] for row in options)
            winners = [row for row in options if row["key"]["rank"] == best]
            if len(winners) > 1:
                run_problems.append(
                    "matched by {} (both {} level)".format(
                        " and ".join(row["accession"] for row in winners),
                        winners[0]["key"]["level"],
                    )
                )
            else:
                winner = winners[0]
                used.add(winner["accession"])
                entry.update(
                    key=winner["accession"],
                    level=winner["key"]["level"],
                    name_template=winner["name"],
                )
                text, errors, multi = fill_template(meta, winner["name"])
                name = text
                run_problems.extend(errors)
                for field in multi:
                    warnings.append("{}: {} has several values".format(run, field))
                if winner["sample"]:
                    custom.add(run)
                    text, errors, multi = fill_template(meta, winner["sample"])
                    sample = text
                    run_problems.extend(errors)
                    for field in multi:
                        warnings.append("{}: {} has several values".format(run, field))
                if len(name) > 200:
                    run_problems.append(
                        "name is {} characters (max 200)".format(len(name))
                    )
                if len(sample) > 200:
                    run_problems.append(
                        "sample is {} characters (max 200)".format(len(sample))
                    )
        uses_geo = (
            winner is not None
            and (
                winner["key"]["column"] == "geo_sample"
                or any(
                    field.startswith("geo_")
                    for field in (
                        template_fields(winner["name"]) + template_fields(winner["sample"])
                    )
                )
            )
        ) or (winner is None and has_gsm_keys)
        if lookup_fields and uses_geo:
            run_problems.extend(geo_problems(meta))
        entry.update(name=name or meta["id"], sample=sample)
        if run_problems:
            entry.update(status="problem", message="; ".join(run_problems))
            for problem in run_problems:
                problems.append("{}: {}".format(run, problem))
        elif name:
            entry["status"] = "named"
        run_entries.append(entry)
        named.append(
            {
                **meta,
                "sample_name": "" if run_problems else name,
                "sample_label": "" if run_problems else sample,
            }
        )

    colliding = sample_name_collisions(named)
    for message in dict.fromkeys(colliding.values()):
        problems.append(message)
    for entry in run_entries:
        message = colliding.get(entry["run_accession"])
        if message:
            existing = entry.get("message")
            entry.update(
                status="problem",
                message="; ".join(text for text in (existing, message) if text),
            )

    checks_problems, checks_warnings = group_checks(named, custom)
    global_problems.extend(checks_problems)
    warnings.extend(checks_warnings)

    for row in keyed:
        if matches[row["accession"]] and row["accession"] not in used:
            warnings.append(
                "{} matched runs but more specific rows named all of them".format(row["accession"])
            )
            extra_entries.append(
                {
                    "key": row["accession"],
                    "level": row["key"]["level"],
                    "name_template": row["name"],
                    "status": "unused",
                    "message": "more specific rows named all its runs",
                }
            )

    problems = list(dict.fromkeys(global_problems + problems))
    for problem in global_problems:
        if not problem.endswith("matched no run"):
            extra_entries.append({"status": "problem", "message": problem})
    warnings = list(dict.fromkeys(warnings))
    for warning in warnings:
        extra_entries.append({"status": "warning", "message": warning})

    def render(entry):
        return "\t".join(
            re.sub(r"[\t\r\n]+", " ", str(entry.get(column) or ""))
            for column in REPORT_COLUMNS
        )

    report = "\n".join(["\t".join(REPORT_COLUMNS)] + [render(entry) for entry in run_entries + extra_entries]) + "\n"
    return named, report, problems, warnings


def write_mapping(path, named, lookup_fields):
    """Write the run -> name mapping read by the download and samplesheet rules."""
    columns = ["run_accession", "sample_name", "sample_label"] + list(lookup_fields)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fout:
        writer = csv.DictWriter(
            fout, fieldnames=columns, delimiter="\t", lineterminator="\n", extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(named)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runinfo", nargs="*", help="per-id runinfo_ftp.tsv files")
    parser.add_argument("--sample-names", required=True, help="CSV/TSV of accessions and names")
    parser.add_argument("--out-dir", required=True, help="results directory")
    parser.add_argument("--download-method", default="ftp")
    parser.add_argument("--ena-metadata-fields", default="")
    args = parser.parse_args()

    try:
        rows = parse_sample_names(args.sample_names)
        check_sample_names(rows, args.download_method, args.ena_metadata_fields)
    except SampleNamesError as error:
        print("Sample names: {}".format(error), file=sys.stderr)
        return 1

    metas = read_runinfo(args.runinfo)
    lookup_rows = []
    lookup_fields = []
    if sample_names_need_ncbi(rows):
        try:
            from sra_ncbi_lookup import NcbiError, lookup, write_rows
        except ImportError as error:
            print("Sample names: cannot load sra_ncbi_lookup.py: {}".format(error), file=sys.stderr)
            return 1
        runs = sorted({(meta["run_accession"], meta["experiment_accession"]) for meta in metas})
        try:
            lookup_rows = lookup(runs)
        except NcbiError as error:
            print("Sample names: NCBI lookup failed: {}".format(error), file=sys.stderr)
            return 1
        lookup_fields = NCBI_LOOKUP_FIELDS
        write_rows(
            Path(args.out_dir, "ngs", "metadata", "ncbi_lookup.tsv"), lookup_rows
        )

    try:
        named, report, problems, warnings = resolve_sample_names(metas, rows, lookup_rows)
    except SampleNamesError as error:
        print("Sample names: {}".format(error), file=sys.stderr)
        return 1

    report_path = os.path.join(args.out_dir, "ngs", "samplesheet", "sample_names_report.tsv")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as fout:
        fout.write(report)
    write_mapping(
        os.path.join(args.out_dir, "ngs", "metadata", "sample_names.tsv"), named, lookup_fields
    )

    for warning in warnings[:20]:
        print("Sample names: {}".format(warning), file=sys.stderr)
    if len(warnings) > 20:
        print(
            "Sample names: {} more warning(s) in {}".format(len(warnings) - 20, report_path),
            file=sys.stderr,
        )
    if problems:
        for problem in problems[:20]:
            print("Sample names: {}".format(problem), file=sys.stderr)
        print(
            "Sample names: {} sample name problem(s); see {}".format(
                len(problems), report_path
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
