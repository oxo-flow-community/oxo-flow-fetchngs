#!/usr/bin/env bash
# Shared --sample_names prefix lookup for the download rules (nf-core/fetchngs
# 2.0.0): upstream sets `ext.prefix = meta.sample_name ?: meta.id` on
# SRA_FASTQ_FTP, ASPERA_CLI and SRATOOLS_FASTERQDUMP. The run mapping is
# written by sample_names.py as a TSV keyed by run accession; without
# --sample_names the file is absent and every rule keeps the meta.id prefix.

sample_name_prefix() {
    # $1: run accession, $2: fallback prefix (meta.id), $3: mapping TSV (may be absent)
    local run="${1:?run accession required}"
    local fallback="${2:?fallback prefix required}"
    local mapping="${3:-}"
    local name=""
    if [ -n "$mapping" ] && [ -s "$mapping" ]; then
        # A run absent from the mapping is the normal fallback branch, not an
        # error: under `set -o pipefail` grep's no-match status must not abort
        # the caller (the mapping may also be missing).
        name=$(grep -F "$(printf '%s\t' "$run")" "$mapping" 2>/dev/null | head -n 1 | cut -f2) || name=""
    fi
    printf '%s\n' "${name:-$fallback}"
}
