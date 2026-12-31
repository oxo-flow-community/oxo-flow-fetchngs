#!/usr/bin/env bash
# Shared per-run FTP download loop for the when-gated branches of the
# oxo-flow-fetchngs port (upstream SRA_FASTQ_FTP, nf-core/fetchngs 2.0.0:
# wget 1.25.0 with the PR 325 wait flags `-t 5 -nv -w 5 --random-wait -c -T 60`,
# conda env envs/gzip-wget.yaml):
#   - sra_fastq_ftp_aspera_fallback  (download_method = 'aspera', sra_tools_fallback)
# The default-config rule (sra_fastq_ftp in main.oxoflow) carries the same
# logic inline: its rendered command is frozen by the byte-identical dry-run
# contract, so new branches live here instead (same pattern as
# sra_prefetch_runs.sh / sra_fastq_sratools_runs.sh).
#
# Usage: sra_fastq_ftp_aspera_runs.sh --sample <sample> --manifest <manifest.tsv> \
#        <runinfo_ftp.tsv> <out_dir> [sample_names_map]
#   --sample    sample name recorded in the manifest header (the rule's
#               {sample} wildcard; every download manifest carries it) — required
#   --manifest  completion manifest path (declared rule output; see
#               scripts/download_manifest.sh) — required
# Processes exactly the rows upstream's `branch` sends to the FTP arm when
# download_method = 'aspera': runs that have an FTP link (fastq_1) but NO
# fasp link (fastq_aspera). The runinfo tsv is partitioned with the sibling
# rules of the same toggle: rows with a fasp link are downloaded by
# sra_fastq_aspera, rows with neither link are prefetched by
# sra_prefetch_fallback / sra_fastq_sratools_fallback — every run is
# downloaded exactly once, by whichever branch upstream's `branch` would pick.
set -euo pipefail

manifest=""
sample=""
while [ $# -gt 0 ]; do
    case "$1" in
        --sample)
            sample="${2:?sample name required}"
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
out_dir="${2:?out dir required}"
name_map="${3:-}"
[ -n "$manifest" ] || { echo "ERROR: --manifest is required" >&2; exit 2; }
[ -n "$sample" ] || { echo "ERROR: --sample is required" >&2; exit 2; }

source scripts/download_manifest.sh
manifest_begin "$manifest" "$sample"
trap manifest_cleanup EXIT

fastq_dir="$out_dir/ngs/fastq"
md5_dir="$fastq_dir/md5"
mkdir -p "$fastq_dir" "$md5_dir"

source scripts/sample_name_prefix.sh

# Resolve column indices from the header (default ENA metadata fields)
header=$(head -n 1 "$tsv")
source scripts/runinfo_columns.sh
c_id=$(col_of id)
c_run=$(col_of run_accession)
c_fq1=$(col_of fastq_1)
c_fq2=$(col_of fastq_2)
c_md51=$(col_of md5_1)
c_md52=$(col_of md5_2)
c_se=$(col_of single_end)
c_fasp=$(col_of fastq_aspera)

# One row per run: download each FastQ file and verify its md5sum
tail -n +2 "$tsv" | while read -r line; do
    run_id=$(printf '%s' "$line" | cut -f "$c_id")
    run=$(printf '%s' "$line" | cut -f "$c_run")
    fq1=$(printf '%s' "$line" | cut -f "$c_fq1")
    md51=$(printf '%s' "$line" | cut -f "$c_md51")
    fasp=$(field_of "$line" "$c_fasp")
    if [ -n "$fasp" ]; then
        echo "INFO: ${run_id} has a fasp link; handled by sra_fastq_aspera, skipping here" >&2
        continue
    fi
    if [ -z "$fq1" ]; then
        echo "INFO: no FTP link for ${run_id}; handled by the sra-tools fallback (sra_prefetch_fallback), skipping here" >&2
        continue
    fi
    prefix=$(sample_name_prefix "$run" "$run_id" "$name_map")
    # Download only when the file is absent or fails its md5 (idempotent
    # re-runs). A corrupt pre-existing file must be removed and the download
    # staged under a fresh temp name: passing `-c -O "$out"` to an existing
    # corrupt file sends a Range and appends to it, so the md5 check can never
    # recover. Stage, verify, then atomically rename into place.
    fetch_verified() {
        url="$1"
        out="$2"
        expected="$3"
        base=$(basename "$out")
        if [ -s "$out" ] && printf '%s  %s\n' "$expected" "$base" | (cd "$fastq_dir" && md5sum -c - > /dev/null 2>&1); then
            manifest_add_file "ngs/fastq/$base" "$out" "md5:$expected"
            return 0
        fi
        rm -f "$out"
        stage_dir=$(mktemp -d "$fastq_dir/.fetch_${base}.XXXXXX")
        stage_file="$stage_dir/$base"
        cleanup_fetch() { rm -rf "$stage_dir"; }
        wget -t 5 -nv -w 5 --random-wait -c -T 60 -O "$stage_file" "$url" || { cleanup_fetch; exit 1; }
        [ -s "$stage_file" ] || { echo "ERROR: wget produced no/empty output for $base" >&2; cleanup_fetch; exit 1; }
        printf '%s  %s\n' "$expected" "$base" > "$stage_dir/${base}.md5"
        (cd "$stage_dir" && md5sum -c "${base}.md5") || { cleanup_fetch; exit 1; }
        mv "$stage_file" "$out" || { cleanup_fetch; exit 1; }
        cp "$stage_dir/${base}.md5" "$md5_dir/${base}.md5" || { cleanup_fetch; exit 1; }
        cleanup_fetch
        manifest_add_file "ngs/fastq/$base" "$out" "md5:$expected"
    }
    se=$(printf '%s' "$line" | cut -f "$c_se")
    if [ "$se" = "true" ]; then
        fetch_verified "$fq1" "$fastq_dir/${prefix}.fastq.gz" "$md51"
    else
        fq2=$(printf '%s' "$line" | cut -f "$c_fq2")
        md52=$(printf '%s' "$line" | cut -f "$c_md52")
        fetch_verified "$fq1" "$fastq_dir/${prefix}_1.fastq.gz" "$md51"
        fetch_verified "$fq2" "$fastq_dir/${prefix}_2.fastq.gz" "$md52"
    fi
done
manifest_finish
trap - EXIT
