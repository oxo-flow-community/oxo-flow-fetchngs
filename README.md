# oxo-flow-fetchngs — Fetching public sequencing data: FastQ download, metadata and samplesheets

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

[![CI](https://github.com/oxo-flow-community/oxo-flow-fetchngs/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-fetchngs/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

> Official port of [`nf-core/fetchngs`](https://github.com/nf-core/fetchngs) @ `2.0.0` — same tool versions and equivalent analysis steps, invoked through oxo-flow. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/).

Fetch metadata and raw data from public databases: SRA / ENA / DDBJ / GEO
sequencing runs and PRIDE proteomics projects. Given a list of database
identifiers — run accessions (SRR/ERR/DRR), experiments, studies, biosamples,
GEO series, or PRIDE project ids (PXD) — the pipeline retrieves the ENA run
metadata, downloads the FastQ files (FTP by default, or sra-tools / Aspera /
fastq-dl; a run without FTP/fasp links falls back to sra-tools like upstream),
validates FTP/Aspera downloads against their ENA md5 sums and sra-tools
archives with vdb-validate (fastq-dl uses its own verification), and auto-creates
a samplesheet plus sample id-mappings and a MultiQC mappings config under
`ngs/`, ready for downstream nf-core pipelines such as rnaseq, atacseq,
mag 5.x, detaxizer or viralmetagenome. PRIDE project files are listed under
`proteomics/metadata/` and downloaded under `proteomics/files/<PXD>/`.
Optional `--sample_names` names the runs from templates, with an NCBI GEO
lookup and a report.

## Installation

### 1. Install oxo-flow

Requires **oxo-flow >= 0.35.0** (the CI and all results below use **0.36.1**).
Release binary (recommended):

```bash
curl -fL -o oxo-flow.tar.gz \
  https://github.com/Traitome/oxo-flow/releases/download/v0.36.1/oxo-flow-v0.36.1-x86_64-unknown-linux-gnu.tar.gz
echo "bd5bd067a211aea105c5c8ddb33ab4e17fa243f7a1b9669b13aed504775b158f  oxo-flow.tar.gz" | sha256sum -c -
tar xzf oxo-flow.tar.gz
sudo mv oxo-flow /usr/local/bin/
```

Alternatively via conda: `conda install -c bioconda oxo-flow-cli` (note: the
conda package may lag behind releases; other platform binaries are available
on the [releases page](https://github.com/Traitome/oxo-flow/releases)).

### 2. Get this workflow

```bash
git clone https://github.com/oxo-flow-community/oxo-flow-fetchngs.git
cd oxo-flow-fetchngs
```

### 3. Requirements

- **Reference data — none.** This workflow downloads data from public
  archives, so no genome FASTA, annotation or indices are required. The only
  input is an ids file: one SRA/ENA/DDBJ/GEO accession or PRIDE project id per
  line (`[config] input`, default `test/fixtures/ids.txt`), kept in sync with
  the `[[sample_groups]]` sources below (the `sra` group drives the sequencing
  path, the `pride` group the PRIDE path). For permanent additions extend
  both the input file and the matching group; a `--samples @sheet.tsv`
  override replaces the sample domain without editing either. Relative
  paths resolve against the workflow directory; absolute paths for
  `[config]` values (`input`, `sample_names`, `dbgap_key`) work as well
  (all rules run from the shared workflow workdir). The
  shipped fixture includes SRA ids plus `PXD000001` (its default `RAW` file
  is ~220 MB) so the PRIDE branch is visible in the default plan; use
  `--samples` or remove the PXD id for an SRA-only run.
- **Compute** — up to 2 CPUs / 12 GB per rule: the FastQ-download rules
  (`sra_fastq_ftp` 1 thread / 1 GB, `sra_fastq_fastqdl` and
  `sra_fastq_ftp_aspera_fallback` 2 threads / 12 GB, `sra_fastq_sratools`
  2 threads / 8 GB) are the heaviest; metadata/samplesheet rules use
  1 thread / 1-6 GB; `sra_prefetch` 1 thread / 2 GB; `sra_fastq_aspera`
  1 thread / 4 GB. Download and metadata rules carry a 4 h time limit.
  The tool thread flags follow the rule's `[rules.resources] threads` via
  `{threads}` (upstream passes `$task.cpus`): fasterq-dump `--threads`,
  pigz `--processes` and fastq-dl `--cpus` all use the configured rule
  threads (default 2 for the conversion and fastq-dl rules).
- **Metadata fields** — `--ena_metadata_fields` must include the minimal
  upstream fields `run_accession`, `experiment_accession`, `library_layout`,
  `fastq_ftp` and `fastq_md5` (checked at startup); the empty default uses the
  upstream field list. Optional fields such as `fastq_aspera` may be omitted:
  the download rules treat an absent field as empty and fall back to FTP or
  sra-tools.
- **Network** — outbound access to ENA over FTP (wget `-t 5 -nv -w 5
  --random-wait -c -T 60`, 2 retries); no credentials required. Corrupt
  pre-existing downloads are removed and each download is staged under a
  fresh temp name, md5-verified, then atomically renamed (so `-c` cannot
  append to a corrupt file); fallback FTP downloads use the same repair.
  A run whose metadata has neither an FTP nor a fasp link is routed to
  sra-tools by default, matching upstream; with the `sra_tools_fallback`
  opt-out it is skipped with a warning and its samplesheet row carries the
  ENA links (or blank FastQ columns when no link exists), never a dangling
  local path. A run with a fasp link (`fastq_aspera`) but no FTP link
  (`fastq_1`) under `download_method = "ftp"` fails loudly before any
  download: upstream's `branch` closure sends it to the FTP arm, where
  `SRA_FASTQ_FTP` fails on the empty `fastq_1`, and the fallback only handles
  runs with neither link. Re-run such data with `download_method = "aspera"`;
  the samplesheet rule also refuses these rows, so a run can never emit a
  local `ngs/fastq/...` path that no rule downloads. The `sratools` branch reaches the NCBI SRA endpoints (prefetch /
  fasterq-dump) and the NCBI locate endpoint used for the md5 check of
  checksum-less prefetch archives; the `aspera` branch needs ENA fasp on
  port 33001 plus outbound internet at runtime (the 4.28.0 `aspera-cli`
  package bootstraps ascp and its RSA bypass key via
  `ascli conf ascp install`; a directory lock serializes concurrent SDK
  bootstrap). The `fastq-dl` branch queries ENA and downloads from ENA's own
  mirrors. The PRIDE branch reaches `www.ebi.ac.uk` and
  `ftp.pride.ebi.ac.uk`; each `pridepy` call is wrapped in GNU
  `timeout --signal=TERM --kill-after=30s <pride_timeout_seconds>s`
  (default 3600 s) because pridepy's internal HTTP clients have no timeout.
  `--sample_names` with GSM rows or `geo_*` / `ncbi_*` fields also reaches
  NCBI E-utilities.
- **Tools / environments** — **conda environments only**, one pinned spec per
  upstream module environment under `envs/*.yaml` (bioconda + conda-forge),
  declared per rule in `main.oxoflow` as `[rules.environment] conda =
  "envs/<name>.yaml"`. Every rule (including every `when`-gated download
  branch, dbGaP, PRIDE and the aggregation rules) uses a conda env; there is
  no container layer and no Docker/Singularity requirement. The specs pin
  the upstream nf-core/fetchngs 2.0.0 tool versions and their installed conda
  closure from public bioconda/conda-forge packages. **Conda or mamba is
  required.** `oxo-flow run` creates each content-addressed conda environment
  (`<name>-<hash8>`, hash of the YAML content) on first use and reuses it; no
  manual activation is needed. Inspect/check them with
  `oxo-flow env list main.oxoflow` and `oxo-flow env check main.oxoflow`
  (`env check` verifies backend/spec readiness; it does not build envs). For
  pre-staged/offline hosts, create the exact runtime envs ahead of time with
  `conda env create -n <yaml-name>-<sha256(envs/<spec>)[:8]> -f envs/<spec>`.
- **Tests (optional)** — running `bash test/run.sh` needs `oxo-flow`,
  `bash`, and Python >= 3.11 on `PATH` as `python3` (the offline env-pin
  audit imports `tomllib`); `test/run.sh` checks the interpreter up front.
  The workflow itself does not use this host Python; every rule runs in its
  pinned conda environment.
- **Disk** — `results/ngs/fastq/` grows with the downloaded FastQ files plus
  `md5/` checksums; the total depends on your input size.
  `results/ngs/metadata/` holds the raw/owned runinfo tables (and, for the
  `fastq-dl` branch, the per-run `*-run-info.tsv` / `*-run-mergers.tsv`);
  `results/ngs/samplesheet/` stays small. `results/proteomics/files/<PXD>/`
  grows with the selected PRIDE files.

### Environment mapping (upstream module images to pinned conda specs)

Every rule and gated branch uses a pinned conda environment; no
`docker`/`singularity` directive remains in `main.oxoflow`, `envs/`, or the
helper scripts. Each spec pins its complete installed conda closure (exact
`name=version` entries), seeded from the upstream nf-core/fetchngs 2.0.0
module `environment.yml` pins and its lock files where those exist.

| Upstream module image / environment | oxo-flow env spec | Key pinned tools (full closure pinned) | Rules |
|---|---|---|---|
| `python:3.13.7` (SRA_IDS_TO_RUNINFO, SRA_NCBI_LOOKUP, check_ids) | `envs/python313.yaml` | `python=3.13.7`, `coreutils=9.12`, `sed=4.10` | `check_ids`, `sra_ids_to_runinfo`, `sra_sample_names` |
| `python:3.9--1` (SRA_RUNINFO_TO_FTP, MULTIQC_MAPPINGS_CONFIG, ownership, samplesheet) | `envs/python39.yaml` | `python=3.9.5` | `sra_runinfo_to_ftp`, `sra_run_ownership`, `sra_apply_ownership`, `sra_to_samplesheet`, `multiqc_mappings_config` |
| `gzip_wget:041a8ba200c3fa3f` | `envs/gzip-wget.yaml` | `gzip=1.14`, `wget=1.25.0`, `coreutils=9.12`, `grep=3.12` | `sra_fastq_ftp`, `sra_fastq_ftp_aspera_fallback` |
| `sra-tools_curl:c1e36977de327cd2` (prefetch lock) | `envs/sra-tools-curl.yaml` | `sra-tools=3.2.1`, `curl=8.14.1`, `ncbi-vdb=3.4.1`, `coreutils=9.12`, `grep=3.12`, `sed=4.10` | `sra_prefetch`, `sra_prefetch_fallback`, `sra_prefetch_dbgap` |
| `sra-tools_pigz:dd7a0b6dd85ec25a` (fasterq-dump lock) | `envs/sra-tools-pigz.yaml` | `sra-tools=3.2.1`, `pigz=2.8`, `ncbi-vdb=3.4.1`, `coreutils=9.12`, `grep=3.12`, `sed=4.10` | `sra_fastq_sratools`, `sra_fastq_sratools_fallback`, `sra_fastq_sratools_dbgap` |
| `fastq-dl:4.0.1--0758300a069ba945` | `envs/fastq-dl.yaml` | `fastq-dl=4.0.1`, `python=3.13.16`, `pysradb=2.5.1`, `sracha=0.7.1`, `wget=1.25.0`, `coreutils=9.12`, `grep=3.12` | `sra_fastq_fastqdl` |
| `aspera-cli:4.28.0--hdfd78af_0` | `envs/aspera-cli.yaml` | `aspera-cli=4.28.0`, `ruby=4.0.10`, `coreutils=9.12`, `findutils=4.10.0`, `grep=3.12` (ascp bootstrapped at runtime) | `sra_fastq_aspera` |
| `pridepy:0.0.16` (stream-files-metadata + download-file) | `envs/pridepy.yaml` | `pridepy=0.0.16`, `python=3.15.2`, `httpx=0.27.2`, `boto3=1.44.15`, `requests=2.34.2`, `coreutils=9.12` | `pride_files_metadata`, `pride_download` |
| system backend (previous unversioned bash/coreutils) | `envs/coreutils.yaml` | `coreutils=9.12` | `combine_samplesheets`, `combine_mappings` |

The real tool entry points are provided by the pinned packages
(`prefetch`/`fasterq-dump`/`vdb-validate`/`vdb-config` from `sra-tools`,
`fastq-dl`, `ascli` from `aspera-cli`, `pridepy`); no wrapper-only package
and no repo-local installer (`envs/_tools`) is used. `test/env_pin_audit.py`
audits the specs offline; optional `RUN_ENV_SOLVE=1` resolves every spec for
linux-64/glibc 2.28.

## Usage

```bash
# 1. install oxo-flow (see Installation)
# 2. prepare data: an ids file (one SRA/ENA/DDBJ/GEO id or PRIDE PXD id per
#    line) + matching sample sources (see test/fixtures/ids.txt and
#    [[sample_groups]])
# 3. preview the plan
oxo-flow dry-run main.oxoflow
# 4. run
oxo-flow run main.oxoflow -j 8
#    (relative config paths resolve inside the workflow directory; the default
#     out_dir `results` works from the workflow checkout)
# 5. run a subset
oxo-flow run main.oxoflow -t combine_samplesheets --samples first:2
# 6. PRIDE ids only
oxo-flow run main.oxoflow --samples PXD000001
```

### Run on your own IDs

Write an ids file (one SRA/ENA/DDBJ/GEO accession or PRIDE `PXD…` project id
per line) and a matching sample-group sheet (`name` and `samples` columns):

```text
SRR9984183
DRR028935
ERR1160846
PXD000001
```

```tsv
name	samples
sra	SRR9984183,DRR028935,ERR1160846
pride	PXD000001
```

The group names `sra` and `pride` are significant — the rules route by
`wildcard.group`, so keep sequencing identifiers in `sra` and PRIDE project
ids in `pride`. `[config] input` is validated in full by `check_ids`, while
the selected sample groups drive the per-id expansion; a `--samples @ids.tsv`
override replaces the sample domain without editing the workflow. Run flags
come before `KEY=VALUE` overrides:

```bash
# Preview and run your cohort against your ids file:
oxo-flow dry-run main.oxoflow --samples @ids.tsv input=/path/ids.txt
oxo-flow run main.oxoflow -j 8 --samples @ids.tsv input=/path/ids.txt

# Subset or PRIDE-only (names must be in the selected sheet/groups; keep the
# ids file matching for permanent edits):
oxo-flow run main.oxoflow --samples PXD000001 input=/path/ids.txt
oxo-flow run main.oxoflow -t combine_samplesheets --samples first:2 input=/path/ids.txt
```

For a permanent setup, edit `[config] input` and the `[[sample_groups]]`
`sra` / `pride` entries in `main.oxoflow` to the same identifiers. Add
`sample_names=/path/names.csv` when using `--sample_names`, and
`out_dir=/path/results` to change the output root. Relative paths resolve
inside the workflow directory; absolute paths work for any `[config]` value.

Results land in `results/`:

```
ngs/fastq/                 downloaded FastQ files + md5/ checksums
ngs/metadata/              *.runinfo_ftp.tsv, the fastq-dl tables, and
                           ncbi_lookup.tsv / sample_names.tsv with --sample_names
ngs/samplesheet/           samplesheet.csv, id_mappings.csv,
                           multiqc_config.yml (+ sample_names_report.tsv)
ngs/custom/                user-settings.mkfg for the sra-tools branches
ngs/sra/                   sra-tools prefetch intermediates (kept in results)
proteomics/metadata/       <PXD>.files.json
proteomics/files/<PXD>/    downloaded PRIDE files (not with --skip_download)
pipeline_info/             input_ids.txt
```

The workflow root also gains `.fetchngs/` with the internal selected-id
manifests (`sra_ids.txt` / `pride_ids.txt`, gitignored).

### Configuration

All `[config]` keys in `main.oxoflow` (run flags come before `KEY=VALUE`
overrides):

| key | default | allowed / units | notes |
|---|---|---|---|
| `out_dir` | `results` | directory | output root (`results/ngs/`, `results/proteomics/`, `results/pipeline_info/`) |
| `input` | `test/fixtures/ids.txt` | path | ids file, one SRA/ENA/DDBJ/GEO accession or PRIDE `PXD…` id per line; validated in full by `check_ids`; keep in sync with `[[sample_groups]]` or override with `--samples @sheet.tsv` |
| `ena_metadata_fields` | (empty) | comma list | empty = upstream default ENA metadata fields; a custom list must include `run_accession`, `experiment_accession`, `library_layout`, `fastq_ftp` and `fastq_md5` (checked at startup by `check_ids`); optional fields such as `fastq_aspera` may be omitted |
| `download_method` | `ftp` | `ftp`, `sratools`, `aspera`, `fastq-dl` | selects the download branch; upstream 2.0.0's `aws` is not ported and, like any value outside these choices, fails fast at config validation — see [Download method scope](#download-method-scope) |
| `extra_fastqdl_args` | (empty) | fastq-dl flags | extra flags for `fastq-dl`, e.g. `--protocol https` (`extra_fastqdl_args='--protocol https'`) |
| `skip_download` | `false` | bool | fetch metadata (and PRIDE file list), write samplesheet/report, download no FastQ/PRIDE files; FastQ columns carry ENA links. Upstream 2.0.0 renamed `--skip_fastq_download`; the old name is not declared |
| `sample_names` | (empty) | CSV/TSV path | columns `accession`, `name`, optional `sample`; names FastQ files/samples from metadata templates and enables the NCBI GEO lookup for GSM rows or `geo_*`/`ncbi_*` fields; not available with `fastq-dl`; see the upstream [naming documentation](https://nf-co.re/fetchngs/usage#naming-samples-and-fastq-files) and `test/fixtures/sample_names*.csv`; problems stop the run before download and are listed in `ngs/samplesheet/sample_names_report.tsv` |
| `sra_tools_fallback` | `true` | bool | per-run triage for runs without the method's links: on by default so link-less runs download via sra-tools under `ftp`/`aspera`/`fastq-dl`; `false` skips them with a warning and writes ENA links/blank columns in the samplesheet (documented deviation). A fasp-only row (fasp link, no FTP link) under `download_method = "ftp"` is not link-less: it fails loudly in the FTP rule and the samplesheet (upstream sends it to the failing FTP arm); use `download_method = "aspera"` |
| `dbgap_key` | (empty) | path (`.ngc`/`.jwt`) | dbGaP authorized-access certificate for the sratools branch (env-routed/sensitive); empty = public data only |
| `nf_core_pipeline` | (empty) | `ampliseq`, `atacseq`, `detaxizer`, `mag`, `metatdenovo`, `rnaseq`, `sarek`, `taxprofiler`, `viralmetagenome`, `viralrecon` | tailors the samplesheet; `metatdenovo`/`viralrecon` add no extra columns |
| `nf_core_rnaseq_strandedness` | `auto` | string | strandedness written to the samplesheet for `nf_core_pipeline = "rnaseq"` (e.g. `auto`, `forward`, `reverse`, `unstranded`) |
| `sample_mapping_fields` | `experiment_accession,run_accession,sample_accession,experiment_alias,run_alias,sample_alias,experiment_title,sample_title,sample_description` | comma list | drives `id_mappings.csv` and `multiqc_config.yml` |
| `email` | (empty) | string | upstream parity only; no runtime effect — no completion email is sent (see [Completion notifications](#completion-notifications-not-available-in-this-release)) |
| `email_on_fail` | (empty) | string | upstream parity only; no runtime effect — no failure email is sent (see [Completion notifications](#completion-notifications-not-available-in-this-release)) |
| `proteomics_file_categories` | `RAW` | comma list of `RAW`, `PEAK`, `SEARCH`, `RESULT`, `SPECTRUM_LIBRARY`, `OTHER`, `FASTA` | PRIDE categories to download; must be unique and in canonical order (validated at the config boundary including dry-run); SDRF files are always downloaded when present |
| `pride_timeout_seconds` | `3600` | seconds | per-call GNU `timeout` bound for every `pridepy` metadata/download call (pridepy 0.0.16 has no built-in HTTP timeout); a timed-out call fails without stale output (deviation from upstream) |

### Completion notifications (not available in this release)

Upstream's `PIPELINE_COMPLETION` summary email is **not active** in this
port: the `[workflow] on_complete` / `on_error` hooks are not declared
because standalone `oxo-flow cluster submit` rejects workflow lifecycle
hooks (the local `run` and `run --profile` paths execute them if declared),
so **no completion email is sent**. `scripts/pipeline_completion.sh` keeps
the upstream summary/troubleshooting logic for when hooks can be declared
without breaking standalone cluster-submit compatibility, and `email` /
`email_on_fail` remain in `main.oxoflow` only for upstream config parity
(both default empty and have no runtime effect — do not rely on them).

## Fidelity

Default-parameters main execution path (`--download_method ftp`,
`--skip_download false`, no `--sample_names`). The port mirrors the
nf-core/fetchngs 2.0.0 rules with pinned tool versions (see "Environment
mapping" above); the detailed rule-by-rule table and per-branch deviations
live in [PORTING.md](PORTING.md).

| branch / area | oxo-flow handling |
|---|---|
| input validation + metadata | `check_ids` validates ids/fields and splits selected SRA/PRIDE ids into internal manifests; `sra_ids_to_runinfo` fetches ENA metadata with retries and fail-closed validation; `sra_runinfo_to_ftp` derives FastQ links; `sra_run_ownership` + `sra_apply_ownership` deduplicate overlapping accessions (`unique()`) |
| FastQ downloads | `ftp` (wget + md5 verify, staged/atomic, corrupt-file repair), `sratools` (prefetch + `vdb-validate` + fasterq-dump + pigz, optional dbGaP certificate), `aspera` (runtime `ascli conf ascp install`, md5 verify), `fastq-dl` (ENA mirrors, extra args) — each when-gated by `download_method` |
| per-run fallback / dbGaP | `sra_tools_fallback=true` routes runs lacking the method's links to FTP/Aspera fallback or sra-tools, matching upstream `branch`; `false` skips them with a warning and ENA links/blank columns in the samplesheet; a fasp-only run (no `fastq_1`, non-empty `fastq_aspera`) under `download_method = "ftp"` fails loudly in `sra_fastq_ftp` and `sra_to_samplesheet` (upstream's branch sends it to the FTP arm, which fails on the empty `fastq_1`; the fallback handles only runs with neither link) — use `download_method = "aspera"`; `dbgap_key` enables the certificate branch |
| samplesheet + mappings | `sra_to_samplesheet` mirrors upstream `buildPipelineMap` for all `nf_core_pipeline` targets; `combine_samplesheets` / `combine_mappings` gather selected ids with `keepHeader` + sorted rows; `multiqc_mappings_config` writes `multiqc_config.yml` |
| `--sample_names` | `sra_sample_names` resolves run/experiment/sample/study precedence, collisions and the 200-character limit, with NCBI GEO lookup for GSM/geo/ncbi fields and a report; validation runs after metadata fetch but before any download |
| PRIDE (`PXD…`) | `pride_files_metadata` lists project files (JSON-validated) and `pride_download` selects `proteomics_file_categories` + SDRF, downloads with `pride_timeout_seconds` timeouts and checksum/size verification, then atomically publishes under `proteomics/files/<PXD>/` |
| completion / versions | `scripts/pipeline_completion.sh` has the upstream summary logic but lifecycle hooks are not declared because standalone `cluster submit` rejects them (`run` and `run --profile` execute them if declared; no email is sent); `versions.yml` is available via `oxo-flow report --versions-yml` |

## Download method scope

Upstream `nf-core/fetchngs` 2.0.0
([`nextflow_schema.json`](https://github.com/nf-core/fetchngs/blob/a41a9e370a3731188c713ac1a374ea10084f2491/nextflow_schema.json)
`download_method.enum`, and the `branch` closure in
[`subworkflows/local/sra_fetch_fastq/main.nf`](https://github.com/nf-core/fetchngs/blob/a41a9e370a3731188c713ac1a374ea10084f2491/subworkflows/local/sra_fetch_fastq/main.nf))
accepts five values: `aspera`, `aws`, `fastq-dl`, `ftp` and `sratools`. The
port's config boundary (`main.oxoflow` `download_method` choices) accepts the
four ported values and rejects every other value before any rule is planned
(`scripts/sra_to_samplesheet.py` repeats the same guard for direct invocation):

| upstream `download_method` value | port status | oxo-flow handling |
|---|---|---|
| `ftp` (upstream default) | supported | `sra_fastq_ftp` plus the upstream per-run sra-tools fallback |
| `sratools` | supported | `sra_prefetch` + `sra_fastq_sratools` (`*_dbgap` variants with `dbgap_key`) |
| `aspera` | supported | `sra_fastq_aspera` with the per-run FTP/sra-tools fallbacks |
| `fastq-dl` | supported | `sra_fastq_fastqdl` + unconditional per-run sra-tools fallback (`--sample_names` rejected as upstream) |
| `aws` | **not ported — fail-fast** | config validation exits non-zero before planning: `Error: invalid value 'aws' for config 'download_method'. Allowed: [ftp, sratools, aspera, fastq-dl]` (see [Excluded upstream branches](#excluded-upstream-branches)) |
| any other string (e.g. `bogus`) | rejected — fail-fast | same `invalid value '<value>'` error naming the value and the allowed set |

The boundary is covered by executed dry-run tests for all five upstream
values plus an invalid value, and by mutation self-tests showing that
weakening the config choices lets `aws` plan a run with no download rule.

## Excluded upstream branches

- **`--download_method aws` (P2, optional download variant)** — not ported.
  Upstream stages per-run `s3://sra-pub-run-odp/sra/<run>/<run>` objects with
  Nextflow's anonymous S3 filesystem (upstream tests set
  `aws.client.anonymous = true`) and falls back to sra-tools per run when the
  object is missing. The pinned oxo-flow release's S3 backend is
  feature-gated and resolves credentials from environment variables only
  (`docs/guide/src/reference/cloud-storage.md`: "All cloud backends are
  feature-gated and are not included by default"), so it cannot express the
  anonymous per-run existence branch; and no upstream-pinned environment
  bundles sra-tools with an S3 client, so a faithful branch would need a new
  composite environment plus a per-run manifest. The default, sratools,
  aspera and fastq-dl paths are ported. See `metadata.json` (`excluded`).

## Known limitations

- **Network:** the download and metadata rules contact public endpoints from
  the machine running the workflow: ENA over FTP (default `ftp`), NCBI SRA
  (`sratools`; prefetch/fasterq-dump plus the NCBI locate endpoint for
  checksum-less archives), ENA fasp on port 33001 plus outbound internet for
  runtime `ascli conf ascp install` (`aspera`), ENA mirrors (`fastq-dl`),
  `www.ebi.ac.uk` / `ftp.pride.ebi.ac.uk` (PRIDE), and NCBI E-utilities for
  `--sample_names` with GSM/`geo_*`/`ncbi_*` fields. No host-side proxy/cache
  or mirror is embedded; air-gapped clusters need an outbound network bridge
  or local mirror configured by the operator.
- **Cluster/offline:** every rule's inputs and outputs live on the shared
  workdir (no `localrule = true`). Environments are content-addressed pinned
  conda specs under `envs/`; for `--skip-env-setup`/offline cluster runs,
  pre-stage the exact `<yaml-name>-<sha256(spec)[:8]>` environments on the
  compute nodes. Completion/error emails are not sent in this release
  because workflow lifecycle hooks are not declared for standalone
  `cluster submit` compatibility (see "Completion notifications").
- **Sample/group sync:** ids used for per-id expansion must be listed in the
  matching `[[sample_groups]]` source (`sra` or `pride`). `[config] input` is
  validated in full by `check_ids`, but the groups drive expansion, so keep
  the ids file and groups in sync for permanent edits; a `--samples @sheet.tsv`
  override replaces the domain without editing either. The group names `sra`
  and `pride` are significant (rules route by `wildcard.group`).
- **Download branches:** the sra-tools, Aspera and fastq-dl methods are
  when-gated branches (`download_method = "sratools"` / `"aspera"` /
  `"fastq-dl"`). The upstream per-run triage is on by default
  (`sra_tools_fallback = true`); setting it `false` skips link-less runs with
  a warning and writes ENA links/blank columns in the samplesheet instead of
  nonexistent local paths (documented deviation). A fasp-only run (fasp link,
  no FTP link) under `download_method = "ftp"` is rejected loudly by the FTP
  rule and the samplesheet rather than silently skipped (upstream's branch
  sends it to the FTP arm, which fails on the empty `fastq_1`; the fallback
  only takes runs with neither link) — use `download_method = "aspera"`.
  `--download_method aws` is not ported and is rejected at config validation (see [Download method scope](#download-method-scope)).
- **Sequential per-id work:** each rule instance processes the runs of one
  input id sequentially (upstream runs per-run processes in parallel); `-j`
  parallelism applies across input ids. PRIDE files are downloaded
  sequentially within one project (one instance per PXD), so upstream's
  `maxForks = 5` parallel PRIDE cap is not replicated.
- **Resources:** some values are tuned smaller than upstream labels —
  SRATOOLS_PREFETCH 1 CPU / 2 GB (upstream 2 / 12 GB), SRATOOLS_FASTERQDUMP
  2 CPUs / 8 GB (upstream 6 / 36 GB / 8 h), ASPERA_CLI 1 CPU / 4 GB (upstream
  6 / 36 GB / 8 h), FASTQDL 2 CPUs / 12 GB (upstream 6 / 36 GB / 8 h);
  SRA_FASTQ_FTP uses 1 CPU / 1 GB as upstream 2.0.0. The tool thread flags
  still follow each rule's configured threads (`{threads}`, upstream
  `$task.cpus`), so raising `[rules.resources] threads` scales them.
- **Published intermediates / manifests:** `ngs/sra/` (prefetch
  intermediates), raw and ownership-filtered runinfo tables in
  `ngs/metadata/`, and `ngs/custom/user-settings.mkfg` (created when a
  sra-tools rule runs) are kept under `results/` because oxo-flow requires
  declared outputs. File-producing download rules declare a per-instance
  completion manifest under `ngs/manifests/<sample>.<rule>.tsv` (PRIDE:
  `proteomics/manifests/...`) recording paths, byte sizes and integrity
  tokens atomically after success; unchanged samples are skipped and
  `--rerun` re-verifies every file. Failed runs remove the previous manifest
  and leave no partial output; fatal signal termination outside shell EXIT
  traps is outside this cleanup guarantee. See `scripts/download_manifest.sh`.
- **Strict shells:** inline rule shells and shared download helpers run under
  `set -euo pipefail`; missing mapping/column lookups are treated as an empty
  value rather than a pipeline failure.
- **`--sample_names` timing:** validation/resolution run after ENA metadata
  fetch (upstream validates at pipeline start) but before any FastQ download;
  `ngs/metadata/sample_names.tsv` is a port-side run mapping, and
  `ngs/samplesheet/sample_names_report.tsv` matches the upstream report shape.
- **Changing the cohort with the same `out_dir`:** use `--rerun` (oxo-flow
  exempts its injected `samples_list` from checkpoint invalidation, so a
  plain resume keeps previous aggregate outputs/internal manifests) or a
  fresh `out_dir`.
- **Curation:** double-check the auto-created samplesheet before downstream
  use — public databases do not reliably hold strandedness/controls, and ENA
  metadata is appended as extra columns to help manual curation. The nf-core
  `versions.yml` is produced by `oxo-flow report --versions-yml <file>
  main.oxoflow`, not a runtime rule.

## Test

```bash
bash test/run.sh
```

The suite is a real gate (CI runs the same script with oxo-flow 0.36.1):
`validate`, `lint`, offline helper/env-pin checks, the offline executed
branch suites (real rendered rule shells with deterministic fixtures and
stubbed network tools for FTP/sra-tools/Aspera/fastq-dl, fallback and dbGaP
branches, `skip_download`, `--sample_names`, PRIDE, all `nf_core_pipeline`
targets, failure/rerun/stale cleanup, completion-manifest content and
cleanup), a dry-run matrix across all five upstream `download_method` values
(all supported methods, with unported `aws` and invalid values failing closed,
plus mutation self-tests) and all `nf_core_pipeline` targets, and a debug wildcard
check, workflow/metadata consistency checks, README/config consistency tests
(config table keys/defaults, Python prerequisite, backup location,
failure-injection coverage and lifecycle-hook behavior on local `run`,
`run --profile` and standalone `cluster submit`), and the completion-script
contract. It needs
`oxo-flow`, `bash`, and Python >= 3.11 (with `tomllib`) on `PATH` as
`python3`; `test/run.sh` checks the interpreter up front. It does not build
conda environments or use the network. Optional
`RUN_ENV_SOLVE=1 python3 test/env_pin_audit.py` resolves every env spec for
linux-64/glibc 2.28 on a conda host.

**Non-destructive:** before cleaning the tree, `test/run.sh` backs up any
existing `results/`, `.oxo-flow/` and `logs/` to a hidden
`.oxo-test-backup.*` directory in the checkout's parent directory (falling
back to `${TMPDIR:-/tmp}` if the parent is not writable) and restores them on
exit (including on failure), so it is safe to run in a checkout containing
real outputs. Paths are preserved by their full relative path (nested paths
are not collapsed to a basename), and restoration is fail-closed: if any path
cannot be restored, the backup is retained and reported and the suite exits
non-zero (preserving a failing test's status). `test/preserve_outputs_test.sh`
verifies this in a private sandbox and runs first, including backup-creation
and restore failure injection through the real `test/run.sh` (plus
direct-helper tests for copy-fallback and empty-path failures).

## Source

Upstream: **[nf-core/fetchngs](https://github.com/nf-core/fetchngs)** @
`2.0.0` (commit `a41a9e370a3731188c713ac1a374ea10084f2491`), MIT license.
Re-ported to 2.0.0 on 2026-12-13; this workflow may lag behind upstream
releases. See [NOTICE.md](NOTICE.md) for attribution.

## License

Apache-2.0. Copyright (c) 2026 oxo-flow-community. Upstream attribution in
[NOTICE.md](NOTICE.md); the upstream MIT license is included verbatim at
[LICENSE.upstream](LICENSE.upstream).
