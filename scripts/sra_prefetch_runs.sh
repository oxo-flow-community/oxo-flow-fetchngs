#!/usr/bin/env bash
# Shared per-run sra-tools prefetch loop for the when-gated branches of the
# oxo-flow-fetchngs port (upstream SRATOOLS_PREFETCH +
# CUSTOM_SRATOOLSNCBISETTINGS, nf-core/fetchngs 2.0.0):
#   - sra_prefetch_dbgap     (download_method = 'sratools', dbgap_key set)
#   - sra_prefetch_fallback  (download_method = 'ftp'/'aspera' + sra_tools_fallback,
#                             and the per-run triage of download_method = 'fastq-dl')
# The default-config rule (sra_prefetch in main.oxoflow) carries the same
# logic inline: its rendered command is frozen by the byte-identical dry-run
# contract, so new branches live here instead.
#
# Usage: sra_prefetch_runs.sh [--fallback] --manifest <manifest.tsv> \
#        <runinfo_ftp.tsv> <sra_dir> [certificate]
#   --fallback  only process runs whose metadata has NEITHER an FTP link
#               (fastq_1) NOR a fasp link (fastq_aspera) — the upstream
#               branch condition `!meta.fastq_aspera && !meta.fastq_1`
#   --manifest  completion manifest path (declared rule output; see
#               scripts/download_manifest.sh) — required
#   certificate dbGaP authorized-access certificate; `.ngc` -> `--ngc`,
#               `.jwt` -> `--perm` (upstream SRATOOLS_PREFETCH shell logic;
#               like upstream the certificate is also honoured on the triage
#               branches — upstream passes params.dbgap_key to the sratools
#               subworkflow for every download method)
set -euo pipefail

fallback=false
manifest=""
while [ $# -gt 0 ]; do
    case "$1" in
        --fallback)
            fallback=true
            shift
            ;;
        --manifest)
            manifest="${2:?manifest path required}"
            shift 2
            ;;
        --)
            shift
            break
            ;;
        *)
            break
            ;;
    esac
done
tsv="${1:?runinfo tsv required}"
sra_dir="${2:?sra dir required}"
cert="${3:-}"
[ -n "$manifest" ] || { echo "ERROR: --manifest is required" >&2; exit 2; }

source scripts/download_manifest.sh
manifest_begin "$manifest" "$(basename "$sra_dir")"
trap manifest_cleanup EXIT

mkdir -p "$sra_dir"

# Upstream CUSTOM_SRATOOLSNCBISETTINGS: one NCBI settings file per pipeline,
# published under ngs/custom (sra_dir = <out>/ngs/sra/<sample>).
source scripts/ncbi_settings.sh
custom_dir=$(dirname "$(dirname "$sra_dir")")/custom
case "$custom_dir" in
    /*) ;;
    *) custom_dir="$PWD/$custom_dir" ;;
esac

# Upstream certificate handling (SRATOOLS_PREFETCH shell block)
cert_args=""
if [ -n "$cert" ]; then
    case "$cert" in
        *.jwt) cert_args="--perm $cert" ;;
        *.ngc) cert_args="--ngc $cert" ;;
    esac
fi

# Resolve column indices from the header (default ENA metadata fields)
header=$(head -n 1 "$tsv")
source scripts/runinfo_columns.sh
c_run=$(col_of run_accession)
c_fq1=$(col_of fastq_1)
c_fasp=$(col_of fastq_aspera)

# Upstream prefetch retry policy: 5 attempts, 1 s base delay, 100 s max
source scripts/retry_with_backoff.sh

# One row per run: prefetch the SRA record, then validate it. The retry
# helper manages failed attempts itself, so `set -e` is disabled around the
# call and the captured status is checked explicitly.
tail -n +2 "$tsv" | while read -r line; do
    run=$(printf '%s' "$line" | cut -f "$c_run")
    fq1=$(printf '%s' "$line" | cut -f "$c_fq1")
    fasp=$(field_of "$line" "$c_fasp")
    if [ "$fallback" = "true" ] && { [ -n "$fq1" ] || [ -n "$fasp" ]; }; then
        # This run has download links: it is handled by the ftp branch
        continue
    fi
    if [ -z "$run" ]; then
        echo "WARNING: row without run_accession skipped" >&2
        continue
    fi
    (
        cd "$sra_dir"
        # Create the shared NCBI settings lazily: a fully linked ftp/aspera
        # cohort must not publish ngs/custom when no run reaches sra-tools.
        ncbi_settings "$custom_dir"
        # Upstream 2.0.0 SRATOOLS_PREFETCH script block echoes the effective
        # retry policy (args2) and the final prefetch arguments.
        echo "5 1 100"
        echo "$cert_args"
        set +e
        retry_with_backoff 5 1 100 prefetch $cert_args "$run"
        prefetch_status=$?
        set -e
        if [ "$prefetch_status" -ne 0 ]; then
            echo "prefetch failed for $run after retries" >&2
            exit "$prefetch_status"
        fi
        # check file integrity using vdb-validate or (when archive contains
        # no checksums) md5sum (upstream retry_with_backoff.sh; sra-tools
        # 3.2.1 prefetch writes a per-run directory)
        integrity="vdb-validate"
        vdb-validate "$run" > vdb-validate_result.txt 2>&1 || exit 1
        if grep -q "checksums missing" vdb-validate_result.txt; then
            VALID_MD5SUMS=$(curl --silent --fail --location --retry 3 --retry-delay 60 "https://locate.ncbi.nlm.nih.gov/sdl/2/retrieve?filetype=run&acc=$run")
            LOCAL_MD5SUMS=$(md5sum "$run"/* | cut -f1 -d' ')
            if ! grep -q -F -f <(echo "$LOCAL_MD5SUMS") <(echo "$VALID_MD5SUMS"); then
                echo "MD5 sum check failed" 1>&2
                exit 1
            fi
            integrity="vdb-validate+md5"
        fi
        # manifest_add resolves MANIFEST_TMP to an absolute path, so it works
        # from this subshell (cwd is the prefetch directory).
        manifest_add "ngs/sra/$(basename "$sra_dir")/$run" "-" "$integrity"
    )
done
manifest_finish
trap - EXIT
