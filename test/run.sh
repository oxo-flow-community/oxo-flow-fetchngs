#!/usr/bin/env bash
# Acceptance test for the oxo-flow-fetchngs port.
# Usage: ./test/run.sh            (uses ./main.oxoflow)
set -euo pipefail
cd "$(dirname "$0")/.."
OXO=${OXO:-oxo-flow}
export OXO

# env_pin_audit.py imports tomllib (Python >= 3.11); fail early with a clear
# message instead of partway through the suite on a system python3.
if ! python3 -c 'import tomllib' >/dev/null 2>&1; then
    echo "ERROR: test/run.sh requires Python >= 3.11 (with tomllib) on PATH as python3" >&2
    exit 1
fi

# Fresh state: engine's freshness gate skips rules whose outputs already
# exist; results/ and .oxo-flow are gitignored leftovers from live runs.
# Back up any pre-existing user outputs first and restore them on exit.
source test/lib_preserve.sh
if ! tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/oxo-fetchngs-test.XXXXXX"); then
    echo "ERROR: could not create temporary directory for test outputs" >&2
    exit 1
fi
cleanup_on_exit() {
    local rc=$?
    local restore_rc=0
    restore_outputs || restore_rc=$?
    if [ "$restore_rc" -ne 0 ]; then
        echo "ERROR: test/run.sh cleanup could not restore all pre-existing outputs (restore rc=$restore_rc); backup retained" >&2
        if [ "$rc" -eq 0 ]; then
            rc=$restore_rc
        fi
    fi
    if ! rm -rf -- "$tmpdir" 2>/dev/null; then
        echo "WARNING: could not remove test temporary directory '$tmpdir'" >&2
    fi
    exit "$rc"
}
trap cleanup_on_exit EXIT
preserve_outputs results .oxo-flow logs
echo "==> Output preservation safety checks"
bash test/preserve_outputs_test.sh
rm -rf results .oxo-flow logs

fail_if_match() {  # <pattern> <file>: fail when pattern is present
    if grep -q -- "$1" "$2"; then
        echo "unexpected match '$1' in $2" >&2
        exit 1
    fi
}

echo "==> no localrule = true (the slurm cluster path rejects local rules)"
if grep -nE '^[[:space:]]*localrule[[:space:]]*=[[:space:]]*true' main.oxoflow; then
    echo "localrule = true found; remove it so --profile slurm can run" >&2
    exit 1
fi

echo "==> no lifecycle hooks (standalone cluster submit rejects them; local run and run --profile execute them)"
if grep -nE '^[[:space:]]*(on_complete|on_error|on_success|on_failure|pre_exec)[[:space:]]*=' main.oxoflow; then
    echo "lifecycle/exec hook found; remove it so standalone cluster submit remains accepted" >&2
    exit 1
fi

echo "==> no container directives; every rule uses a pinned conda env"
# All rules and gated branches converted to content-addressed conda envs.
container_hits=$(grep -nHE '^[[:space:]]*(docker|singularity|container)[[:space:]]*[:=]|docker://|singularity[[:space:]]*[:=]|quay\.io|biocontainers|wave\.seqera' \
    main.oxoflow envs/*.yaml scripts/* 2>/dev/null || true)
if [ -n "$container_hits" ]; then
    echo "container directives/references remain:"
    echo "$container_hits"
    exit 1
fi
python3 test/env_pin_audit.py

echo "==> validate"
"$OXO" validate main.oxoflow

echo "==> lint (warnings are acceptable, errors are not)"
"$OXO" lint main.oxoflow

echo "==> helper + env + executed branch tests (offline; no conda needed)"
python3 -m unittest discover -s test -p 'test_*.py'
python3 -I scripts/sra_ids_to_runinfo.py --self-test
python3 -I scripts/sra_ncbi_lookup.py --self-test
for script in scripts/*.sh; do
    bash -n "$script"
done

echo "==> workflow/metadata consistency"
python3 - <<'PY'
import json
import re
import sys

main = open("main.oxoflow", encoding="utf-8").read()
metadata = json.load(open("metadata.json", encoding="utf-8"))
version = re.search(r'^version = "([^"]+)"', main, re.MULTILINE).group(1)
assert version == metadata["source"]["tag"], (version, metadata["source"]["tag"])
assert re.search(r"^sha = \"([0-9a-f]{40})\"", main, re.MULTILINE) is None
rules = re.findall(r'^name = "([^"]+)"', main, re.MULTILINE)
# [workflow] name and [[sample_groups]] names come first; rule names follow.
rule_names = [name for name in rules if name not in ("fetchngs", "sra", "pride")]
assert len(rule_names) == metadata["rule_count"], (len(rule_names), metadata["rule_count"])
missing = [name for name in metadata["scope"] if name not in rule_names]
assert not missing, f"metadata scope names not in main.oxoflow: {missing}"
assert not re.search(r"^skip_fastq_download\s*=", main, re.MULTILINE), "deprecated skip_fastq_download key present"
assert metadata["source"]["sha"] == "a41a9e370a3731188c713ac1a374ea10084f2491"
PY

echo "==> dry-run with default config"
"$OXO" dry-run main.oxoflow > "$tmpdir/dry-default.txt" 2>&1
grep -qE "would (execute|run)" "$tmpdir/dry-default.txt"
grep -q "pride_files_metadata_pride_PXD000001" "$tmpdir/dry-default.txt"
grep -q "sra_fastq_ftp_sra_SRR9984183" "$tmpdir/dry-default.txt"
grep -q "results/ngs/fastq" "$tmpdir/dry-default.txt"
grep -q "results/ngs/samplesheet/samplesheet.csv" "$tmpdir/dry-default.txt"
grep -q ".fetchngs/sra_ids.txt" "$tmpdir/dry-default.txt"
grep -q ".fetchngs/pride_ids.txt" "$tmpdir/dry-default.txt"
grep -q "env=conda" "$tmpdir/dry-default.txt"
fail_if_match "env=singularity" "$tmpdir/dry-default.txt"
fail_if_match "env=docker" "$tmpdir/dry-default.txt"
fail_if_match "env=system" "$tmpdir/dry-default.txt"
# Download rules declare per-instance completion manifests keyed by sample/
# group; the former output=[] fan-out and no-pipefail preflight warnings are
# gone.
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_ftp.tsv" "$tmpdir/dry-default.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_prefetch_fallback.tsv" "$tmpdir/dry-default.txt"
grep -q "results/proteomics/manifests/PXD000001.pride_download.tsv" "$tmpdir/dry-default.txt"
fail_if_match "SCI-AGG-RACE" "$tmpdir/dry-default.txt"
fail_if_match "SCI-PIPE-FAIL-DISABLED" "$tmpdir/dry-default.txt"
# Every planned rule reports env=conda (no container/system backend left).
python3 - "$tmpdir/dry-default.txt" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
plan = re.search(r"Plan: would run: (\d+)", text)
assert plan, "plan headline missing"
envs = re.findall(r"^\s+env=(.+)$", text, re.MULTILINE)
assert envs, "no env lines in dry-run"
assert set(envs) == {"conda"}, sorted(set(envs))
assert len(envs) == int(plan.group(1)), (len(envs), plan.group(1))
PY
# upstream 2.0.0 routes link-less runs to sra-tools under every method: the
# per-run fallback is on by default
grep -q "sra_prefetch_fallback_sra_SRR9984183" "$tmpdir/dry-default.txt"
grep -q "sra_fastq_sratools_fallback_sra_SRR9984183" "$tmpdir/dry-default.txt"
# overlapping accessions are collapsed by the ownership rules
grep -q "sra_run_ownership" "$tmpdir/dry-default.txt"
grep -q "sra_apply_ownership_sra_SRR9984183" "$tmpdir/dry-default.txt"

echo "==> dry-run: explicit default ftp plan matches the default plan"
"$OXO" dry-run main.oxoflow --download_method ftp > "$tmpdir/dry-ftp.txt" 2>&1
python3 - "$tmpdir/dry-default.txt" "$tmpdir/dry-ftp.txt" <<'PY'
import re, sys
def plan(path):
    text = open(path, encoding="utf-8").read()
    return re.findall(r"^(?:Plan:.*|\s+\d+\.\s+.*)$", text, re.MULTILINE)
default, ftp = plan(sys.argv[1]), plan(sys.argv[2])
assert default == ftp, "explicit --download_method ftp changed the default plan"
assert default, "default plan missing"
PY

echo "==> dry-run: PRIDE-only selection"
"$OXO" dry-run main.oxoflow --samples PXD000001 > "$tmpdir/dry-pride.txt" 2>&1
grep -q "pride_download_pride_PXD000001" "$tmpdir/dry-pride.txt"
fail_if_match "sra_fastq_ftp_sra_" "$tmpdir/dry-pride.txt"

echo "==> dry-run: --skip_download"
"$OXO" dry-run main.oxoflow --skip_download true > "$tmpdir/dry-skip.txt" 2>&1
grep -q "sra_to_samplesheet_sra_SRR9984183" "$tmpdir/dry-skip.txt"
# upstream still fetches the PRIDE file list with --skip_download
grep -q "pride_files_metadata_pride_PXD000001" "$tmpdir/dry-skip.txt"
fail_if_match "sra_fastq_ftp_sra_SRR9984183" "$tmpdir/dry-skip.txt"
fail_if_match "pride_download_pride" "$tmpdir/dry-skip.txt"

echo "==> dry-run: --sample_names"
"$OXO" dry-run main.oxoflow --sample_names test/fixtures/sample_names.csv > "$tmpdir/dry-names.txt" 2>&1
grep -q "sra_sample_names" "$tmpdir/dry-names.txt"
grep -q "ngs/metadata/sample_names.tsv" "$tmpdir/dry-names.txt"
grep -q "ngs/samplesheet/sample_names_report.tsv" "$tmpdir/dry-names.txt"
"$OXO" dry-run main.oxoflow --skip_download true --sample_names test/fixtures/sample_names.csv > "$tmpdir/dry-names-skip.txt" 2>&1
grep -q "sra_sample_names" "$tmpdir/dry-names-skip.txt"

echo "==> dry-run: nf-core samplesheet targets and download methods"
for pipeline in ampliseq atacseq detaxizer mag metatdenovo rnaseq sarek taxprofiler viralmetagenome viralrecon; do
    "$OXO" dry-run main.oxoflow --nf_core_pipeline "$pipeline" > "$tmpdir/dry-$pipeline.txt" 2>&1
    grep -q "sra_to_samplesheet_sra_SRR9984183" "$tmpdir/dry-$pipeline.txt"
done
"$OXO" dry-run main.oxoflow --download_method sratools > "$tmpdir/dry-sratools.txt" 2>&1
grep -q "sra_prefetch_sra_SRR9984183" "$tmpdir/dry-sratools.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_prefetch.tsv" "$tmpdir/dry-sratools.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_sratools.tsv" "$tmpdir/dry-sratools.txt"
"$OXO" dry-run main.oxoflow --download_method sratools --dbgap_key dummy.ngc > "$tmpdir/dry-dbgap.txt" 2>&1
grep -q "sra_prefetch_dbgap_sra_SRR9984183" "$tmpdir/dry-dbgap.txt"
grep -q "sra_fastq_sratools_dbgap_sra_SRR9984183" "$tmpdir/dry-dbgap.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_prefetch_dbgap.tsv" "$tmpdir/dry-dbgap.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_sratools_dbgap.tsv" "$tmpdir/dry-dbgap.txt"
fail_if_match "sra_prefetch_sra_SRR9984183" "$tmpdir/dry-dbgap.txt"
"$OXO" dry-run main.oxoflow --download_method aspera > "$tmpdir/dry-aspera.txt" 2>&1
grep -q "sra_fastq_aspera_sra_SRR9984183" "$tmpdir/dry-aspera.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_aspera.tsv" "$tmpdir/dry-aspera.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_ftp_aspera_fallback.tsv" "$tmpdir/dry-aspera.txt"
"$OXO" dry-run main.oxoflow --download_method fastq-dl extra_fastqdl_args='--protocol https' > "$tmpdir/dry-fastqdl.txt" 2>&1
grep -q "sra_fastq_fastqdl_sra_SRR9984183" "$tmpdir/dry-fastqdl.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_fastqdl.tsv" "$tmpdir/dry-fastqdl.txt"
grep -q -- "--protocol https" "$tmpdir/dry-fastqdl.txt"
"$OXO" dry-run main.oxoflow --sra_tools_fallback true > "$tmpdir/dry-fallback.txt" 2>&1
grep -q "sra_prefetch_fallback_sra_SRR9984183" "$tmpdir/dry-fallback.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_prefetch_fallback.tsv" "$tmpdir/dry-fallback.txt"
grep -q "results/ngs/manifests/SRR9984183.sra_fastq_sratools_fallback.tsv" "$tmpdir/dry-fallback.txt"
"$OXO" dry-run main.oxoflow --sra_tools_fallback false > "$tmpdir/dry-nofallback.txt" 2>&1
fail_if_match "sra_prefetch_fallback_sra_SRR9984183" "$tmpdir/dry-nofallback.txt"

echo "==> download_method boundary: upstream-unported aws and unknown values fail closed before planning"
for bad in aws bogus; do
    if "$OXO" dry-run main.oxoflow --download_method "$bad" > "$tmpdir/dm-$bad.txt" 2>&1; then
        echo "download_method $bad must be rejected (fail-closed boundary)"
        exit 1
    fi
    grep -qF "Error: invalid value '$bad' for config 'download_method'. Allowed: [ftp, sratools, aspera, fastq-dl]" "$tmpdir/dm-$bad.txt"
    fail_if_match "Plan:" "$tmpdir/dm-$bad.txt"
done
if "$OXO" dry-run main.oxoflow --download_method=aws > "$tmpdir/dm-aws-eq.txt" 2>&1; then
    echo "download_method=aws must be rejected (fail-closed boundary)"
    exit 1
fi
grep -qF "Error: invalid value 'aws' for config 'download_method'. Allowed: [ftp, sratools, aspera, fastq-dl]" "$tmpdir/dm-aws-eq.txt"
fail_if_match "Plan:" "$tmpdir/dm-aws-eq.txt"

echo "==> invalid options fail fast (unknown pipeline/category)"
if "$OXO" dry-run main.oxoflow --nf_core_pipeline not_a_pipeline > "$tmpdir/pipeline.txt" 2>&1; then
    echo "unknown nf_core_pipeline must be rejected"
    exit 1
fi
grep -q "invalid value" "$tmpdir/pipeline.txt"
if "$OXO" dry-run main.oxoflow --proteomics_file_categories NOPE > "$tmpdir/categories.txt" 2>&1; then
    echo "unknown proteomics category must be rejected at the config boundary"
    exit 1
fi
grep -q "invalid value 'NOPE'" "$tmpdir/categories.txt"
python3 scripts/pride_files_to_download.py test/fixtures/pride_files.json NOPE > "$tmpdir/pride.txt" 2>&1 && {
    echo "unknown proteomics category must be rejected"
    exit 1
} || true
grep -q "Invalid option for '--proteomics_file_categories'" "$tmpdir/pride.txt"

echo "==> debug: expanded commands contain no literal {wildcards}"
"$OXO" debug main.oxoflow > "$tmpdir/debug.txt" 2>&1
if grep -qE '\{(sample|group|config)' "$tmpdir/debug.txt"; then
    echo "unexpanded wildcards in debug output"
    exit 1
fi

echo "==> completion notification script (PIPELINE_COMPLETION port): empty config = no-op, exit 0"
# 7-arg contract: <status> <email> <email_on_fail> <succeeded> <failed>
# <skipped> <out_dir>
bash scripts/pipeline_completion.sh completed "" "" 1 0 0 results

echo "PASS"
