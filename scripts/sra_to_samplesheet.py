#!/usr/bin/env python3
"""oxo-flow port of the samplesheet/mappings generation (nf-core/fetchngs 2.0.0).

Upstream 2.0.0 keeps the CHANNEL_SRA_CREATE_CSV subworkflow
(subworkflows/local/channel_sra_create_csv/main.nf) and changes only
`buildPipelineMap`:

1. `<id>.samplesheet.csv` — one row per run with the sample name, the FastQ
   paths and every remaining ENA metadata column. The FastQ file names follow
   the branch upstream's FETCHNGS `branch` closure assigns to the run:
     - ftp / aspera arms: `<prefix>[_1|_2].fastq.gz`
       (prefix = `sample_name` from --sample_names, else `<experiment>_<run>`)
     - sratools arm (fasterq-dump 3.2.1, `--split-files --outfile
       <prefix>.fastq` + the `exclude_third` mv): single-end
       `<prefix>.fastq.gz`, paired-end `<prefix>_1.fastq.gz` /
       `<prefix>_2.fastq.gz` (the third/outfile is moved aside; the
       '.'-in-path workaround, ncbi/sra-tools#865)
     - fastq-dl arm: the fastq-dl module's own names, keyed by the run
       accession: `<run>[_1|_2].fastq.gz` (single-end `<run>.fastq.gz`)
   With `--skip_download` no FastQ file is produced, so the ENA FTP/Aspera
   link from the runinfo table is written instead (upstream: ch_sra_metadata
   keeps the ENA columns when the download block is skipped).
2. A run with a fasp link (`fastq_aspera`) but no FTP link (`fastq_1`) under
   `download_method = 'ftp'` is rejected (exit 1, no outputs written): the
   upstream `branch` closure keeps it on the FTP arm and passes an empty
   `fastq_1` to SRA_FASTQ_FTP, which fails on the missing URL. It is not
   link-less, so the per-run sra-tools fallback does not take it either.
   Writing local `ngs/fastq/...` paths for such a row would point at files
   no rule ever downloads.
3. `<id>.mappings.csv` — the sample-id mapping restricted to the columns
   given by `--sample_mapping_fields`, validated against the available keys.
4. `--download_method` values outside the ported set (`ftp`, `sratools`,
   `aspera`, `fastq-dl`) — upstream 2.0.0's `aws` and any unknown string —
   are rejected (exit 1, no outputs written). oxo-flow's config validation
   rejects them before any rule runs; this is the script-level guard.

nf-core pipeline extras follow 2.0.0 `buildPipelineMap`:

- mag 5.x: `sample,run,group,short_reads_1,short_reads_2,
  short_reads_platform,long_reads,long_reads_platform`; Oxford Nanopore and
  PacBio runs (by `instrument_platform`) go in `long_reads`, all others in
  `short_reads_1/2`; `group` is `study_accession` (or `0`);
  `long_reads_platform` is set only for ONT (ENA cannot tell PacBio HiFi
  from CLR).
- detaxizer: one row per run, `sample` = `<sample>_<run>`, with
  `short_reads_fastq_1/2` and `long_reads_fastq_1` (ONT/PacBio).
- viralmetagenome: `sample` = run accession, `group` = the experiment (or
  `--sample_names` label) with every character outside [A-Za-z0-9.-]
  replaced by `-`, plus `fastq_1`/`fastq_2`.
- ampliseq → run='', atacseq → replicate=1, rnaseq → strandedness,
  sarek → patient=sample_accession, taxprofiler → fasta='';
  metatdenovo and viralrecon add no extra columns.

Usage: sra_to_samplesheet.py <TSV_IN> <SAMPLESHEET_OUT> <MAPPINGS_OUT> \
       <OUTDIR> <NF_CORE_PIPELINE> <STRANDEDNESS> <MAPPING_FIELDS> \
       <DOWNLOAD_METHOD> <SAMPLE_NAMES_MAP> <SKIP_DOWNLOAD> \
       [SRA_TOOLS_FALLBACK]
"""

import csv
import os
import re
import sys

# Keys removed from the metadata map before writing the samplesheet
# (upstream `meta.subMap(meta.keySet() - [...])` in buildPipelineMap)
REMOVED = {
    "id",
    "md5_1",
    "md5_2",
    "single_end",
    "fastq_1",
    "fastq_2",
    "sample_name",
    "sample_label",
}

# Metadata columns added by the --sample_names NCBI lookup (order matters)
LOOKUP_FIELDS = [
    "geo_status",
    "geo_sample",
    "geo_series",
    "geo_title",
    "geo_organism",
    "ncbi_scientific_name",
]

LONG_READ_PLATFORMS = {"OXFORD_NANOPORE", "PACBIO_SMRT"}
SUPPORTED_DOWNLOAD_METHODS = ("ftp", "sratools", "aspera", "fastq-dl")
PIPELINES = {
    "",
    "ampliseq",
    "atacseq",
    "detaxizer",
    "mag",
    "metatdenovo",
    "rnaseq",
    "sarek",
    "taxprofiler",
    "viralmetagenome",
    "viralrecon",
}


def quote(value):
    return '"{}"'.format(value)


def final_branch(row, download_method):
    """Mirror the FETCHNGS workflow `branch` closure (arm selection)."""
    branch = "ftp"
    if row.get("fastq_aspera") and download_method == "aspera":
        branch = "aspera"
    if download_method == "fastq-dl":
        branch = "fastq-dl"
    if (not row.get("fastq_aspera") and not row.get("fastq_1")) or download_method == "sratools":
        branch = "sratools"
    return branch


def ftp_fasp_only(row, download_method):
    """True for a run with a fasp link (fastq_aspera) but no FTP link
    (fastq_1) under download_method = 'ftp'.

    Upstream's `branch` closure keeps such a run on the FTP arm and passes
    an empty `fastq_1` to SRA_FASTQ_FTP, which fails on the missing URL. It
    is not link-less, so the per-run sra-tools fallback does not take it
    either. Reject the row loudly instead of emitting local ngs/fastq paths
    that no rule ever produces.
    """
    return (
        download_method == "ftp"
        and not row.get("fastq_1")
        and bool(row.get("fastq_aspera"))
    )


def ftp_fasp_only_message(row):
    run_id = row.get("run_accession") or row.get("id", "")
    return (
        "{} has no FTP link (fastq_1) but has a fasp link (fastq_aspera); "
        "download_method = 'ftp' routes this run to the FTP arm upstream, "
        "where SRA_FASTQ_FTP fails on the empty fastq_1. Re-run with "
        "download_method = 'aspera'.".format(run_id)
    )


def row_skipped_by_opt_out(row, download_method, sra_tools_fallback):
    """True when an explicit sra_tools_fallback=false leaves this row with no
    download branch.

    The download rules' gates are authoritative: with the fallback off and
    download_method ftp/aspera, the ftp rule only accepts rows with fastq_1
    and the aspera rule only accepts rows with fastq_aspera; fastq-dl always
    runs the upstream fallback triage and sratools handles every row.  A
    skipped row must not keep a local ngs/fastq path that will never exist.
    """
    if sra_tools_fallback or download_method not in ("ftp", "aspera"):
        return False
    if download_method == "ftp":
        return not row.get("fastq_1")
    return not row.get("fastq_aspera")


def fastq_names(row, branch, prefix):
    """FastQ file names per branch (see module docstring)."""
    single_end = row.get("single_end") == "true"
    if branch == "sratools":
        # fasterq-dump --split-files writes <prefix>_1.fastq / <prefix>_2.fastq
        # (and the <prefix>.fastq "third file", moved aside by the rule);
        # pigz then yields <prefix>_1.fastq.gz / <prefix>_2.fastq.gz.
        if single_end:
            return "{}.fastq.gz".format(prefix), ""
        return "{}_1.fastq.gz".format(prefix), "{}_2.fastq.gz".format(prefix)
    if branch == "fastq-dl":
        run = row.get("run_accession") or row.get("id")
        if single_end:
            return "{}.fastq.gz".format(run), ""
        return "{}_1.fastq.gz".format(run), "{}_2.fastq.gz".format(run)
    # ftp and aspera arms name files after the prefix
    if single_end:
        return "{}.fastq.gz".format(prefix), ""
    return "{}_1.fastq.gz".format(prefix), "{}_2.fastq.gz".format(prefix)


def run_accession(row):
    """Last part of the id (<experiment>_<run>), as upstream runAccession()."""
    return row["id"].rsplit("_", 1)[-1]


def default_sample(row):
    """Upstream: `${meta.id.split('_')[0..-2].join('_')}`."""
    parts = row["id"].split("_")
    return "_".join(parts[:-1]) if len(parts) > 1 else row["id"]


def pipeline_keys(pipeline, header, lookup_fields=()):
    keys = ["sample", "fastq_1", "fastq_2"]
    if pipeline == "mag":
        keys = [
            "sample",
            "run",
            "group",
            "short_reads_1",
            "short_reads_2",
            "short_reads_platform",
            "long_reads",
            "long_reads_platform",
        ]
    elif pipeline == "detaxizer":
        keys = [
            "sample",
            "short_reads_fastq_1",
            "short_reads_fastq_2",
            "long_reads_fastq_1",
        ]
    elif pipeline == "viralmetagenome":
        keys = ["sample", "group", "fastq_1", "fastq_2"]
    else:
        extras = {
            "rnaseq": ["strandedness"],
            "atacseq": ["replicate"],
            "taxprofiler": ["fasta"],
            "ampliseq": ["run"],
            "sarek": ["patient"],
        }
        keys += extras.get(pipeline, [])
    keys += [k for k in header if k not in REMOVED]
    # --sample_names/metadata adds the NCBI lookup columns to every row
    # (upstream meta + ncbiLookupFields()); they come after the ENA columns.
    keys += [k for k in lookup_fields if k not in keys]
    return keys


def build_pipeline_map(row, lookup, pipeline, strandedness, outdir, download_method,
                       skip_download, sra_tools_fallback=True):
    """Port of 2.0.0 buildPipelineMap for one run."""
    sample = (lookup.get("sample_label") if lookup else "") or default_sample(row)
    prefix = (lookup.get("sample_name") if lookup else "") or row["id"]

    if skip_download:
        # No download happens (--skip_download): keep the ENA links from the
        # metadata instead of local FastQ paths.
        fq1, fq2 = row.get("fastq_1", ""), row.get("fastq_2", "")
    elif ftp_fasp_only(row, download_method):
        raise ValueError(ftp_fasp_only_message(row))
    elif row_skipped_by_opt_out(row, download_method, sra_tools_fallback):
        # An explicit sra_tools_fallback=false opt-out leaves the row with no
        # download branch: keep the ENA links instead of dangling local paths.
        fq1, fq2 = row.get("fastq_1", ""), row.get("fastq_2", "")
    else:
        branch = final_branch(row, download_method)
        fq1_name, fq2_name = fastq_names(row, branch, prefix)
        fq1 = "{}/ngs/fastq/{}".format(outdir, fq1_name) if fq1_name else ""
        fq2 = "{}/ngs/fastq/{}".format(outdir, fq2_name) if fq2_name else ""

    metadata = {k: v for k, v in row.items() if k not in REMOVED}
    if lookup:
        for field in LOOKUP_FIELDS:
            if field in lookup:
                metadata[field] = lookup[field]

    if pipeline == "mag":
        platform = row.get("instrument_platform", "")
        is_long = platform in LONG_READ_PLATFORMS
        return {
            "sample": sample,
            "run": run_accession(row),
            "group": row.get("study_accession") or "0",
            "short_reads_1": "" if is_long else fq1,
            "short_reads_2": "" if is_long else fq2,
            "short_reads_platform": "" if is_long else platform,
            "long_reads": fq1 if is_long else "",
            "long_reads_platform": platform if platform == "OXFORD_NANOPORE" else "",
            **metadata,
        }
    if pipeline == "detaxizer":
        is_long = row.get("instrument_platform", "") in LONG_READ_PLATFORMS
        return {
            "sample": "{}_{}".format(sample, run_accession(row)),
            "short_reads_fastq_1": "" if is_long else fq1,
            "short_reads_fastq_2": "" if is_long else fq2,
            "long_reads_fastq_1": fq1 if is_long else "",
            **metadata,
        }
    if pipeline == "viralmetagenome":
        return {
            "sample": run_accession(row),
            "group": re.sub(r"[^A-Za-z0-9.-]", "-", sample),
            "fastq_1": fq1,
            "fastq_2": fq2,
            **metadata,
        }

    pipeline_map = {"sample": sample, "fastq_1": fq1, "fastq_2": fq2}
    if pipeline == "rnaseq":
        pipeline_map["strandedness"] = strandedness
    elif pipeline == "atacseq":
        pipeline_map["replicate"] = 1
    elif pipeline == "taxprofiler":
        pipeline_map["fasta"] = ""
    elif pipeline == "ampliseq":
        pipeline_map["run"] = ""
    elif pipeline == "sarek":
        pipeline_map["patient"] = row.get("sample_accession", "")
    pipeline_map.update(metadata)
    return pipeline_map


def read_lookup(path):
    """Read the --sample_names run mapping, or {} when the file is absent."""
    if not path or not os.path.isfile(path):
        return {}
    with open(path, newline="", encoding="utf-8") as fin:
        return {row["run_accession"]: row for row in csv.DictReader(fin, delimiter="\t")}


def collect_lookup_fields(lookup_by_run):
    """Return the NCBI lookup columns in canonical upstream order.

    Upstream buildPipelineMap appends the static ``ncbiLookupFields()`` list
    to every row; inspecting only the first lookup row would silently drop
    columns that appear on later rows if the table is ever heterogeneous.
    Use the ordered union across every row: known fields keep the upstream
    ``LOOKUP_FIELDS`` order, and any extra string column follows in
    first-seen order (reserved run/name/label keys and ragged ``None`` keys
    are ignored).
    """
    present = []
    for lookup_row in lookup_by_run.values():
        for column in lookup_row:
            if not isinstance(column, str):
                continue
            if column in ("run_accession", "sample_name", "sample_label"):
                continue
            if column not in present:
                present.append(column)
    ordered = [field for field in LOOKUP_FIELDS if field in present]
    ordered += [field for field in present if field not in ordered]
    return ordered


def main():
    if len(sys.argv) not in (11, 12):
        sys.exit(
            "usage: sra_to_samplesheet.py <TSV_IN> <SAMPLESHEET_OUT> <MAPPINGS_OUT> "
            "<OUTDIR> <NF_CORE_PIPELINE> <STRANDEDNESS> <MAPPING_FIELDS> "
            "<DOWNLOAD_METHOD> <SAMPLE_NAMES_MAP> <SKIP_DOWNLOAD> "
            "[SRA_TOOLS_FALLBACK]"
        )
    tsv_in, samplesheet_out, mappings_out, outdir = sys.argv[1:5]
    pipeline, strandedness, mapping_fields, download_method = (
        sys.argv[5],
        sys.argv[6],
        sys.argv[7],
        sys.argv[8],
    )
    sample_names_map, skip_download = sys.argv[9], sys.argv[10].strip().lower() == "true"
    sra_tools_fallback = (
        sys.argv[11].strip().lower() == "true" if len(sys.argv) > 11 else True
    )

    if pipeline not in PIPELINES:
        sys.exit(
            "Invalid option for '--nf_core_pipeline': {}. Valid options: {}".format(
                pipeline, ", ".join(sorted(PIPELINES - {""}))
            )
        )
    if download_method not in SUPPORTED_DOWNLOAD_METHODS:
        sys.exit(
            "ERROR: invalid value '{}' for --download_method. Allowed: [{}] "
            "(upstream 2.0.0 also accepts 'aws', which is not ported).".format(
                download_method, ", ".join(SUPPORTED_DOWNLOAD_METHODS)
            )
        )

    with open(tsv_in, newline="") as fin:
        reader = csv.DictReader(fin, delimiter="\t")
        header = list(reader.fieldnames)
        rows = [dict(row) for row in reader]
    if not rows:
        # A fully shadowed input id (its runs are owned by an earlier,
        # overlapping accession) has no rows: write empty intermediates so
        # the aggregate rules can skip them without a missing-output error.
        open(samplesheet_out, "w").close()
        open(mappings_out, "w").close()
        return

    lookup_by_run = read_lookup(sample_names_map)
    lookup_fields = collect_lookup_fields(lookup_by_run)
    # Upstream buildPipelineMap: `fields = mapping_fields ? ['sample'] + ... : []`
    fields = ["sample"] + [f.strip().lower() for f in mapping_fields.split(",")] if mapping_fields else []
    keys = pipeline_keys(pipeline, header, lookup_fields)
    if len(set(keys + fields)) != len(set(keys)):
        sys.exit(
            "Invalid option for '--sample_mapping_fields': {}.\n"
            "Valid options: {}".format(mapping_fields, ", ".join(keys))
        )

    if not skip_download:
        # Fail before writing any samplesheet/mappings output: a fasp-only row
        # under download_method = 'ftp' would otherwise get local ngs/fastq
        # paths that no rule downloads (and the ftp rule fails on it anyway).
        for row in rows:
            if ftp_fasp_only(row, download_method):
                sys.exit("ERROR: " + ftp_fasp_only_message(row))

    samplesheet_lines = [",".join(quote(k) for k in keys)]
    mapping_lines = [",".join(quote(f) for f in fields)] if fields else [""]

    for row in rows:
        lookup = lookup_by_run.get(row.get("run_accession", ""))
        if not skip_download and row_skipped_by_opt_out(row, download_method, sra_tools_fallback):
            print(
                "WARNING: {} has no usable link for download_method={} with "
                "sra_tools_fallback=false; writing ENA links instead of local "
                "ngs/fastq paths".format(row.get("run_accession", row.get("id", "")), download_method),
                file=sys.stderr,
            )
        pipeline_map = build_pipeline_map(
            row, lookup, pipeline, strandedness, outdir, download_method,
            skip_download, sra_tools_fallback,
        )
        samplesheet_lines.append(",".join(quote(pipeline_map.get(k, "")) for k in keys))
        mapping_lines.append(",".join(quote(pipeline_map.get(f, "")) for f in fields))

    with open(samplesheet_out, "w", newline="") as fout:
        fout.write("\n".join(samplesheet_lines) + "\n")
    with open(mappings_out, "w", newline="") as fout:
        fout.write("\n".join(mapping_lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
