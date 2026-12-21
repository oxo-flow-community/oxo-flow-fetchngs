#!/usr/bin/env bash
# Shared runinfo column helpers for the download/metadata rules.
#
# `sra_runinfo_to_ftp.py` always appends fastq_1/2, md5_1/2 and single_end,
# but the ENA-requested columns are user-configurable: a custom
# --ena_metadata_fields may omit fastq_aspera (or any other optional field).
# Upstream's Groovy branch treats an absent metadata key as null/false, so a
# missing fastq_aspera means "no fasp link" and the run falls back to the FTP
# or sra-tools arm. `field_of` provides the same empty-value semantics instead
# of `cut -f ""`, which would abort the rule.

# Requires the caller to set `header` to the runinfo TSV header line.
col_of() {
    # A column absent from the header is an expected branch (the caller
    # treats the empty result as "no value"); under `set -o pipefail` grep's
    # no-match exit status would otherwise abort the strict rule shell.
    printf '%s\n' "$header" | tr '\t' '\n' | grep -nx "$1" | cut -d: -f1 || true
}

# field_of <line> <column-number>: the field, or empty when the column is absent.
field_of() {
    if [ -n "${2:-}" ]; then
        printf '%s' "$1" | cut -f "$2"
    fi
}
