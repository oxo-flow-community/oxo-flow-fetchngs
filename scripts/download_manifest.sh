#!/usr/bin/env bash
# Completion-manifest helper for the file-producing download rules.
#
# Download rules produce a data-dependent file set (single- vs paired-end
# runs, per-run names, selected PRIDE categories), so the individual FastQ /
# prefetch paths cannot be declared as fixed rule outputs. Without a declared
# output the engine re-executes the rule on every invocation and re-md5s every
# existing file; the per-instance completion manifest is the declared output:
# it records the files/directories this rule instance verified or produced
# (path relative to `out_dir`, byte size, integrity token) and is written
# atomically only after the whole rule succeeds. A failed run removes any
# previous manifest at start and leaves no new one, so the engine never treats
# a partial/failed download as complete.
#
# Manifest format (tab-separated):
#   # fetchngs download manifest v1
#   path	bytes	integrity
#   ngs/fastq/SRX1_SRR1_1.fastq.gz	1234	md5:<hex>
#
# integrity tokens:
#   md5:<hex>           ENA/PRIDE MD5 verified against the file content
#   vdb-validate        prefetch archive validated by `vdb-validate`
#   vdb-validate+md5    vdb-validate plus NCBI locate md5 containment match
#   size                non-empty file with the recorded byte size only
#                       (manifest_add_file rejects zero-byte files)
#   pride-verified      checked by scripts/pride_verify_files.py (size and
#                       recognised checksum when present in metadata)
# Directory rows (prefetch run directories) record `-` as the byte count.
# A failed run removes the previous published manifest and leaves no new one
# or unpublished temp file behind. Any header write failure (including a
# partial write) fails manifest_begin, cleans the temp and returns nonzero.
# Fatal signal termination (e.g. SIGXFSZ under RLIMIT_FSIZE) bypasses shell
# EXIT traps and is outside this cleanup contract, as with any shell trap.
#
# Usage (caller sets strict mode first and owns the EXIT trap; install the
# trap immediately after manifest_begin, before any setup work, so early
# failures also remove the unpublished temp file):
#   source scripts/download_manifest.sh
#   manifest_begin <manifest_path>
#   trap manifest_cleanup EXIT        # removes the unpublished temp file
#   manifest_add_file <relpath> <abs_path> <integrity>  # fails on missing/empty
#   manifest_add <relpath> <bytes> <integrity>
#   manifest_finish                   # atomic publish; caller may `trap - EXIT`

manifest_begin() {
    local path="${1:?manifest path required}"
    case "$path" in
        /*) MANIFEST_PATH="$path" ;;
        *) MANIFEST_PATH="$PWD/$path" ;;
    esac
    MANIFEST_SAMPLE="${2:-}"
    mkdir -p "$(dirname "$MANIFEST_PATH")"
    # A rerun/failed attempt must never leave the previous completion
    # manifest behind: remove the published file before doing any work.
    rm -f "$MANIFEST_PATH"
    MANIFEST_TMP="${MANIFEST_PATH}.tmp.$$"
    rm -f "$MANIFEST_TMP"
    # `set -e` is suppressed inside the `if` condition, so chain every header
    # write explicitly: a failure of line 1 or 2 must fail the whole group
    # rather than being masked by a succeeding later line.
    if ! {
        printf '# fetchngs download manifest v1\n' &&
        { if [ -n "$MANIFEST_SAMPLE" ]; then
              printf '# sample\t%s\n' "$MANIFEST_SAMPLE"
          else
              true
          fi
        } &&
        printf 'path\tbytes\tintegrity\n'
    } > "$MANIFEST_TMP"; then
        rm -f "$MANIFEST_TMP"
        return 1
    fi
}

manifest_cleanup() {
    if [ -n "${MANIFEST_TMP:-}" ]; then
        rm -f "$MANIFEST_TMP"
    fi
}

manifest_add() {
    printf '%s\t%s\t%s\n' "$1" "$2" "$3" >> "$MANIFEST_TMP"
}

manifest_add_file() {
    local rel="${1:?relative path required}"
    local file="${2:?file path required}"
    local integrity="${3:?integrity token required}"
    local bytes
    [ -f "$file" ] || { echo "ERROR: manifest file missing: $file" >&2; return 1; }
    [ -s "$file" ] || { echo "ERROR: manifest file is empty: $file" >&2; return 1; }
    bytes=$(wc -c < "$file" | tr -d ' ')
    manifest_add "$rel" "$bytes" "$integrity"
}

manifest_finish() {
    mv -f "$MANIFEST_TMP" "$MANIFEST_PATH"
    MANIFEST_TMP=""
}
