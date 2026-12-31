#!/usr/bin/env bash
# Shared per-run fasterq-dump + pigz loop for the when-gated branches of the
# oxo-flow-fetchngs port (upstream SRATOOLS_FASTERQDUMP, nf-core/fetchngs
# 2.0.0):
#   - sra_fastq_sratools_dbgap     (download_method = 'sratools', dbgap_key set)
#   - sra_fastq_sratools_fallback  (download_method = 'ftp'/'aspera' + sra_tools_fallback,
#                                    and the per-run triage of download_method = 'fastq-dl')
# See sra_prefetch_runs.sh for the sibling comment about the frozen inline
# copies in main.oxoflow.
#
# Usage: sra_fastq_sratools_runs.sh [--fallback] --threads <n> \
#        --manifest <manifest.tsv> <runinfo_ftp.tsv> <sra_dir> <fastq_dir> \
#        [certificate] [sample_names_map]
#   --fallback  only process runs without FTP/fasp links (same filter as
#               sra_prefetch_runs.sh --fallback)
#   --threads   threads for fasterq-dump and pigz (upstream `$task.cpus`,
#               passed as {threads} by the rule) — required
#   --manifest  completion manifest path (declared rule output; see
#               scripts/download_manifest.sh) — required
#   certificate dbGaP authorized-access certificate; `.ngc` -> `--ngc`,
#               `.jwt` -> `--perm` (upstream SRATOOLS_FASTERQDUMP script logic)
#   sample_names_map  run -> sample_name mapping from --sample_names; the
#               outfile prefix is `sample_name` when set, else `<experiment>_<run>`
set -euo pipefail

fallback=false
threads=""
manifest=""
while [ $# -gt 0 ]; do
    case "$1" in
        --fallback)
            fallback=true
            shift
            ;;
        --threads)
            threads="${2:?threads value required}"
            shift 2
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
fastq_dir="${3:?fastq dir required}"
cert="${4:-}"
name_map="${5:-}"
[ -n "$manifest" ] || { echo "ERROR: --manifest is required" >&2; exit 2; }
[ -n "$threads" ] || { echo "ERROR: --threads is required" >&2; exit 2; }
case "$threads" in
    *[!0-9]*) echo "ERROR: --threads must be a positive integer (got '$threads')" >&2; exit 2 ;;
esac
[ "$threads" -gt 0 ] || { echo "ERROR: --threads must be a positive integer (got '$threads')" >&2; exit 2; }

source scripts/download_manifest.sh
manifest_begin "$manifest" "$(basename "$sra_dir")"
trap manifest_cleanup EXIT

mkdir -p "$fastq_dir"

# fasterq-dump runs from a per-run temp dir, so the prefetch path and the
# output directory must be absolute before the subshell changes directory
# (out_dir is relative in the shared workdir).
case "$sra_dir" in
    /*) ;;
    *) sra_dir="$PWD/$sra_dir" ;;
esac
case "$fastq_dir" in
    /*) ;;
    *) fastq_dir="$PWD/$fastq_dir" ;;
esac

# Upstream CUSTOM_SRATOOLSNCBISETTINGS: one NCBI settings file per pipeline,
# published under ngs/custom (fastq_dir = <out>/ngs/fastq).
source scripts/ncbi_settings.sh
source scripts/sample_name_prefix.sh
custom_dir=$(dirname "$fastq_dir")/custom
case "$custom_dir" in
    /*) ;;
    *) custom_dir="$PWD/$custom_dir" ;;
esac

# Upstream certificate handling (SRATOOLS_FASTERQDUMP script block)
key_file=""
if [ -n "$cert" ]; then
    case "$cert" in
        *.jwt) key_file="--perm $cert" ;;
        *.ngc) key_file="--ngc $cert" ;;
    esac
fi

# Resolve column indices from the header (default ENA metadata fields)
header=$(head -n 1 "$tsv")
source scripts/runinfo_columns.sh
c_id=$(col_of id)
c_run=$(col_of run_accession)
c_fq1=$(col_of fastq_1)
c_fasp=$(col_of fastq_aspera)
c_se=$(col_of single_end)

# One row per run: fasterq-dump the prefetched record, compress with pigz.
# fasterq-dump runs in a per-run temp dir so concurrent rule instances in
# the shared workdir cannot cross-talk (pigz would otherwise glob
# another instance's fastq).
tail -n +2 "$tsv" | while read -r line; do
    run_id=$(printf '%s' "$line" | cut -f "$c_id")
    run=$(printf '%s' "$line" | cut -f "$c_run")
    fq1=$(printf '%s' "$line" | cut -f "$c_fq1")
    fasp=$(field_of "$line" "$c_fasp")
    se=$(printf '%s' "$line" | cut -f "$c_se")
    if [ "$fallback" = "true" ] && { [ -n "$fq1" ] || [ -n "$fasp" ]; }; then
        # This run has download links: it is handled by the ftp branch
        continue
    fi
    if [ -z "$run" ]; then
        echo "WARNING: no run accession for ${run_id}; skipping" >&2
        continue
    fi
    prefix=$(sample_name_prefix "$run" "$run_id" "$name_map")
    # sra-tools 3.2.1 prefetch emits a per-run DIRECTORY (upstream output:
    # path("${id}", type: 'dir'))
    sra_file="$sra_dir/$run"
    if [ ! -d "$sra_file" ]; then
        echo "ERROR: prefetched SRA directory for ${run} not found in $sra_dir" >&2
        exit 1
    fi
    d=".fd_$(basename "$sra_dir")_${run}"
    # A failed attempt may leave a partial temp dir behind; start clean so
    # engine retries cannot mix stale files into the output.
    rm -rf "$d"
    mkdir -p "$d"
    (
        cd "$d"
        # Lazy shared settings, as in sra_prefetch_runs.sh.
        ncbi_settings "$custom_dir"
        # Upstream 2.0.0 SRATOOLS_FASTERQDUMP: the outfile is always
        # <prefix>.fastq; for paired-end runs the "third file" (the outfile
        # itself) is moved out of pigz' *.fastq glob — the workaround for the
        # '.'-in-path bug (ncbi/sra-tools#865).
        outfile="${prefix}.fastq"
        fasterq-dump --split-files --include-technical --threads "$threads" --outfile "$outfile" $key_file "$sra_file"
        if [ "$se" != "true" ]; then
            mv "$outfile" "$prefix" || echo 'No third file'
        fi
        pigz --no-name --processes "$threads" ./*.fastq
        moved=0
        for f in ./*.fastq.gz; do
            [ -f "$f" ] || continue
            base=${f#./}
            [ -s "$f" ] || { echo "ERROR: fasterq-dump/pigz produced an empty $base for $run" >&2; exit 1; }
            mv "$f" "$fastq_dir/$base"
            manifest_add_file "ngs/fastq/$base" "$fastq_dir/$base" size
            moved=$((moved + 1))
        done
        [ "$moved" -gt 0 ] || { echo "ERROR: fasterq-dump/pigz produced no .fastq.gz for $run" >&2; exit 1; }
    )
    rm -rf "$d"
done
manifest_finish
trap - EXIT
