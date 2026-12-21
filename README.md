# oxo-flow-fetchngs — Fetching public sequencing data: FastQ download, metadata and samplesheets

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-fetchngs-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

[![CI](https://github.com/oxo-flow-community/oxo-flow-fetchngs/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-fetchngs/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

> ⇄ Official port of [`nf-core/fetchngs`](https://github.com/nf-core/fetchngs) @ `2.0.0` — same tools, same versions, same commands. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/).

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
  local path. The `sratools` branch reaches the NCBI SRA endpoints (prefetch /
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
- **Tools** — **conda environments only**, one pinned spec per upstream
  module environment under `envs/*.yaml` (bioconda + conda-forge), declared
  per rule in `main.oxoflow` as `[rules.environment] conda =
  "envs/<name>.yaml"`. Every rule (including every `when`-gated download
  branch, dbGaP, PRIDE and the aggregation rules) uses a conda env; there is
  no container layer and no Docker/Singularity requirement. The specs pin
  the exact test tool versions from the upstream nf-core/fetchngs 2.0.0
  module `environment.yml` files (and seed the closure from the upstream
  `.conda-lock` files where shipped), plus the full installed conda closure
  for reproducible builds; see the conversion table below. Everything is
  installed from public bioconda/conda-forge packages, so there is no
  repo-local installer and no helper-bundle hash is needed. Environments
  are content-addressed by the engine (`<name>-<sha256(spec)[:8]>`); build
  them with `oxo-flow env create` (or let the bench host's `env-prebuild`
  stage every spec), and `oxo-flow env check main.oxoflow` reports readiness.
- **Disk** — `results/ngs/fastq/` grows with the downloaded FastQ files plus
  `md5/` checksums; the total depends on your input size.
  `results/ngs/metadata/` holds the raw/owned runinfo tables (and, for the
  `fastq-dl` branch, the per-run `*-run-info.tsv` / `*-run-mergers.tsv`);
  `results/ngs/samplesheet/` stays small. `results/proteomics/files/<PXD>/`
  grows with the selected PRIDE files.

### Container conversion (env mapping)

All rules and gated branches were converted from the upstream container
images to pinned conda environments; no `docker`/`singularity` directive
remains in `main.oxoflow`, `envs/`, or the helper scripts. Every spec pins
its complete installed conda closure (exact `name=version` entries), seeded
from the upstream nf-core/fetchngs 2.0.0 module `environment.yml` pins and
its `.conda-lock/linux_amd64-*.txt` locks where those exist.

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

Configuration lives in the `[config]` block of `main.oxoflow`:

- `input` — the ids file;
- `ena_metadata_fields` — comma-separated ENA metadata fields; empty = the
  upstream default list. A custom list must include the minimal fields
  `run_accession`, `experiment_accession`, `library_layout`, `fastq_ftp` and
  `fastq_md5` (checked at startup by `check_ids`, as upstream); optional
  fields such as `fastq_aspera` may be omitted;
- `download_method` — `ftp` (upstream default), `sratools`, `aspera` or
  `fastq-dl`; each gates its own download branch. **`aws` is not ported** —
  see [Excluded upstream branches](#excluded-upstream-branches);
- `extra_fastqdl_args` — extra fastq-dl flags, e.g.
  `--extra_fastqdl_args '--protocol https'` upstream (oxo-flow CLI override:
  `extra_fastqdl_args='--protocol https'`);
- `skip_download` — upstream 2.0.0 rename of `--skip_fastq_download`; fetch
  metadata (and the PRIDE file list) and write the samplesheet/report without
  downloading any FastQ or PRIDE files. FastQ columns then carry the ENA
  links. Upstream keeps the old name only as a hidden deprecated parameter
  that accepts `false`; this port does not declare it, so use
  `--skip_download`;
- `proteomics_file_categories` — comma-separated PRIDE categories (`RAW`,
  `PEAK`, `SEARCH`, `RESULT`, `SPECTRUM_LIBRARY`, `OTHER`, `FASTA`; default
  `RAW`). The list is validated at the config boundary (also in dry-run), so
  categories must be unique and in canonical order
  `RAW,PEAK,SEARCH,RESULT,SPECTRUM_LIBRARY,OTHER,FASTA`. SDRF files are always
  downloaded when present;
- `sample_names` — CSV/TSV with `accession`, `name` and optional `sample`;
  names FastQ files and samplesheet samples from metadata templates and turns
  on the NCBI GEO lookup when GSM rows or `geo_*` / `ncbi_*` fields are used
  (not available with `fastq-dl`). See the upstream
  [naming documentation](https://nf-co.re/fetchngs/usage#naming-samples-and-fastq-files)
  for the template language; problems stop the run before any FastQ download
  and are listed in `ngs/samplesheet/sample_names_report.tsv`. Examples:
  `test/fixtures/sample_names.csv` and `test/fixtures/sample_names_geo.csv`;
- `sra_tools_fallback` — upstream's per-run triage for runs without the
  method's download links: **on by default**, so a link-less run is downloaded
  with sra-tools under `ftp`, `aspera` and `fastq-dl` (upstream behaviour).
  Set it to `false` to opt out; rows that would need a skipped fallback are
  then omitted from local downloads with a warning and their samplesheet
  `fastq_1`/`fastq_2` columns carry the ENA links (or stay blank when no link
  exists) instead of nonexistent `ngs/fastq` paths (a documented deviation
  from upstream);
- `pride_timeout_seconds` — per-call timeout (seconds, default 3600) applied
  to every `pridepy` metadata/download invocation via GNU coreutils `timeout`;
  pridepy 0.0.16's internal HTTP clients have no built-in timeout. A timed-out
  call fails the rule and leaves no stale output. Upstream has no equivalent
  parameter (documented deviation);
- `dbgap_key` — path to a `.ngc`/`.jwt` dbGaP authorized-access certificate
  for the sratools branch; empty = public data only;
- `nf_core_pipeline` — tailor the samplesheet for `ampliseq`, `atacseq`,
  `detaxizer`, `mag`, `metatdenovo`, `rnaseq`, `sarek`, `taxprofiler`,
  `viralmetagenome` or `viralrecon`;
- `sample_mapping_fields` — drives `id_mappings.csv` and
  `multiqc_config.yml`;
- `email` / `email_on_fail` — completion notifications (see below).

### Completion notifications

Upstream `PIPELINE_COMPLETION` (nf-core `workflow.onComplete` +
`workflow.onError`) is implemented in `scripts/pipeline_completion.sh`, but
the `[workflow] on_complete` / `on_error` hooks are **not declared**: engine
0.36 rejects workflow lifecycle hooks on the cluster path
(Traitome/oxo-flow#1599). The `email` / `email_on_fail` keys are retained for
upstream parity and reserved for when hooks are available; both default
empty (the upstream hooks are no-ops in the default configuration as well):

- `email` — address the run-summary mail is sent to after a run without
  failed rules
- `email_on_fail` — address mailed after a failed run; falls back to
  `email` when empty (nf-core behavior)

No notification is sent by this port while the hooks remain undeclared
(engine 0.36 rejects them on the cluster path; Traitome/oxo-flow#1599). The
script keeps the upstream mail summary (status + `{succeeded}` /
`{failed}` / `{skipped}` counters + `results/` path) and the
`workflow.onError` troubleshooting line; `test/run.sh` checks its direct
invocation contract. Upstream's
`sraCurateSamplesheetWarn` end-of-run log note has no hook: the
auto-created samplesheet should be curated manually (see Known limitations).

## Source

Upstream: **[nf-core/fetchngs](https://github.com/nf-core/fetchngs)** @
`2.0.0` (commit `a41a9e370a3731188c713ac1a374ea10084f2491`), MIT license.
Re-ported to 2.0.0 on 2026-12-13; this workflow may lag behind upstream
releases. See [NOTICE.md](NOTICE.md) for attribution.

## Fidelity

Default-parameters main execution path (`--download_method ftp`,
`--skip_download false`, no `--sample_names`). Rows cover every upstream
process/subworkflow that the default path touches, plus the ported optional
branches.

| Upstream process/rule | oxo-flow rule | Tool (version) | Notes |
|---|---|---|---|
| PIPELINE_INITIALISATION (input schema) | `check_ids` | python 3.13.7 (`envs/python313.yaml`) | Upstream 2.0.0 validates `--input` against `assets/schema_input.json` via the nf-schema plugin (`samplesheetToList`); oxo-flow has no schema plugin, so `scripts/check_ids.py` enforces the same two patterns (SRA/ENA/DDBJ/GEO and PRIDE `PXD\d{6,}`), the same one-id-per-line contract, deduplication, the schema error wording and the upstream minimal `--ena_metadata_fields` check. Outputs `results/pipeline_info/input_ids.txt` (the effective selected ids) plus internal `.fetchngs/sra_ids.txt` / `.fetchngs/pride_ids.txt` manifests — the selected ids split by source, which drive the aggregate samplesheet/multiqc rules and `--sample_names` (so a PRIDE id never needs a sequencing samplesheet and a `--samples` subset never pulls in stale per-id outputs). The fixture file is validated in full; the ids channel itself is the selected `[[sample_groups]]` domain (`sra` / `pride`), so keep `[config] input` and the groups in sync for permanent edits. |
| SRA_IDS_TO_RUNINFO | `sra_ids_to_runinfo` | python 3.13.7 (`envs/python313.yaml`, the upstream 2.0.0 pin) | Upstream `sra_ids_to_runinfo.py` **verbatim from 2.0.0**: bounded retries (4 attempts, 5 s exponential backoff, 300 s cap, 60 s timeout), damaged/truncated/empty ENA replies re-requested and then fatal, an id whose experiment has no runs fails after 2 empty-reply attempts instead of being dropped, `run_accession` required, `--ena_metadata_fields` quoting/whitespace collapse as upstream. One instance per input id. The intermediate `<id>.runinfo.tsv` is kept in `ngs/metadata/` (upstream leaves it unpublished in the work directory; oxo-flow requires declared outputs for the DAG contract). |
| SRA_RUNINFO_TO_FTP | `sra_runinfo_to_ftp` | python 3.9.5 (`envs/python39.yaml`) | `sra_runinfo_to_ftp.py` verbatim (2.0.0 unchanged from 1.13.0), with the port's `lineterminator="\n"` fix so `cut -f` lookups work. Output `<id>.runinfo_ftp.tsv` → `ngs/metadata/`. |
| SRA_FETCH_FASTQ `--sample_names` + SRA_NCBI_LOOKUP (2.0.0) | `sra_sample_names` | python 3.13.7 (`envs/python313.yaml`) | Port of `sraReadSampleNames`, `sraCheckSampleNames`, `resolveSampleNames` and the `sampleName*` helpers of `subworkflows/local/sra_fetch_fastq/main.nf` / `utils_nfcore_fetchngs_pipeline/main.nf`, plus the upstream `bin/sra_ncbi_lookup.py` verbatim for the GEO/organism lookup. Resolves run > experiment > sample > study precedence, fallback chains, collisions, shared-sample checks, 200-character limits and the report; writes `ngs/samplesheet/sample_names_report.tsv`, `ngs/metadata/ncbi_lookup.tsv` (only when needed) and a port-side run mapping `ngs/metadata/sample_names.tsv` read by the download/samplesheet rules. Deviation: validation runs after the metadata fetch (upstream validates at pipeline start); naming problems still fail before any FastQ download. Live check against GSM4907283 reproduced the upstream names (`SRR13055517_GSM4907283_PanCK-ROI009_Homo_sapiens_OTHER`) and sample labels. |
| SRA_FASTQ_FTP | `sra_fastq_ftp` | wget 1.25.0, gzip 1.14, coreutils (`envs/gzip-wget.yaml`, full closure pinned) | wget flags `-t 5 -nv -w 5 --random-wait -c -T 60`, `<prefix>[_1\|_2].fastq.gz` naming (prefix = `--sample_names` name or `<experiment>_<run>`) and `echo md5 … \| md5sum -c` verification byte-identical; each download is staged in a fresh per-file temp dir, md5-verified, then atomically renamed, and a corrupt pre-existing file is removed first so `-c` cannot append to it; fastq → `ngs/fastq/`, md5 → `ngs/fastq/md5/`. Upstream 2.0.0 resource change (PR 411): 1 CPU / 1 GB. The produced file set (single- vs paired-end, per-run names) is data-dependent, so the declared output is a per-instance completion manifest (`ngs/manifests/<sample>.sra_fastq_ftp.tsv`, written atomically after every verified file; see below) — md5 verification in the command stays the correctness gate. Runs without an FTP link are routed to the per-run sratools fallback by default (`sra_tools_fallback = true`, upstream `branch` triage); an explicit `sra_tools_fallback = false` skips them with a warning and the samplesheet writes ENA links/blank columns for them (no dangling local paths). |
| FASTQDL | `sra_fastq_fastqdl` | fastq-dl 4.0.1 (`envs/fastq-dl.yaml`, the upstream 2.0.0 module pin; full closure pinned) | When-gated on `download_method = "fastq-dl"`. `fastq-dl {extra_fastqdl_args} --prefix <id> --accession <run> --cpus 2 --outdir .` — the upstream script with `ext.args = params.extra_fastqdl_args` (2.0.0 PR 415). Runs with neither FTP nor fasp link are triaged to the sratools fallback rules (upstream `branch`), enabled unconditionally for this method. The tool's `<run>[_1\|_2].fastq.gz` outputs move to `ngs/fastq/`, `<id>-run-info.tsv` (+ paired-run `<id>-run-mergers.tsv`, upstream optional) to `ngs/metadata/`; missing or zero-byte outputs fail the rule before publishing. Deviations: `retries = 1` (the module carries no `error_retry` label), and the port keeps 2 threads / 12 GB (upstream `process_medium` is 6 / 36 GB). |
| CUSTOM_SRATOOLSNCBISETTINGS + SRATOOLS_PREFETCH | `sra_prefetch` | sra-tools 3.2.1 + curl 8.14.1 (`envs/sra-tools-curl.yaml`, upstream 2.0.0 module env; full closure pinned) | When-gated branch, off by default (`download_method = "sratools"` + `dbgap_key` empty): per-run `prefetch` under the upstream `retry_with_backoff` policy (5 attempts / 1 s base / 100 s max) + `vdb-validate <run>` and, when the archive carries no checksums, an md5 comparison against the NCBI locate endpoint. One `ngs/custom/user-settings.mkfg` is copied from an existing `vdb-config -o n NCBI_SETTINGS` file when present, otherwise written with a GUID and cloud identity reporting, published as upstream. SRA records land in `ngs/sra/<id>/` (intermediates; upstream leaves them in the work directory). |
| SRATOOLS_FASTERQDUMP | `sra_fastq_sratools` | sra-tools 3.2.1 + pigz 2.8 (`envs/sra-tools-pigz.yaml`, upstream 2.0.0 module env; full closure pinned) | When-gated on `download_method = "sratools"`; depends on `sra_prefetch`. Consumes the per-run prefetch directories. `fasterq-dump --split-files --include-technical --threads 2 --outfile <prefix>.fastq` + the paired-run guard `mv <prefix>.fastq <prefix> \|\| echo 'No third file'` (ncbi/sra-tools#865) + `pigz --no-name --processes 2`. Files land in `ngs/fastq/`; the split files are `<prefix>_1.fastq` / `<prefix>_2.fastq` (plus the `<prefix>.fastq` "third file", moved aside), so paired runs produce `<prefix>_1.fastq.gz` / `<prefix>_2.fastq.gz`. |
| Per-run sratools fallback (upstream FETCHNGS `branch`: runs without FTP/fasp links — gated on `sra_tools_fallback` for ftp/aspera, unconditionally for fastq-dl) | `sra_prefetch_fallback` + `sra_fastq_sratools_fallback` | same sra-tools envs as above (`envs/sra-tools-curl.yaml` / `envs/sra-tools-pigz.yaml`) | On by default for `ftp`/`aspera` (`sra_tools_fallback = true`) and unconditional for `fastq-dl`; processes exactly the rows whose metadata has neither `fastq_1` nor `fastq_aspera` (re-derived from the runinfo tsv), mirroring the sratools-method rules. The FTP rule keeps the runs that do have links. A configured dbGaP certificate flows into the triage too, like upstream. |
| dbGaP (`--dbgap_key`) | `sra_prefetch_dbgap` + `sra_fastq_sratools_dbgap` | same sra-tools envs | When-gated on `download_method = "sratools"` + `dbgap_key` set. The certificate is passed through verbatim (`.ngc` → `--ngc`, `.jwt` → `--perm`) exactly like the upstream modules; the port itself needs no credentials. |
| ASPERA_CLI | `sra_fastq_aspera` | aspera-cli 4.28.0 (`envs/aspera-cli.yaml`, the upstream 2.0.0 pin; Ruby closure pinned) | When-gated on `download_method = "aspera"`: `"$ASCP" -QT -l 300m -P33001 -i "$BYPASS_KEY"` against the `fastq_aspera` fasp links with user `era-fasp`, md5-verified like FTP. 2.0.0 (PR 418) updates the CLI to 4.28.0; ascp is installed at runtime via `ascli conf ascp install` under an atomic mkdir lock with a bounded wait, so concurrent rule instances bootstrap the shared SDK once and the RSA bypass key is read from the SDK directory next to the installed ascp (the 1.13.0 `assets/aspera_bypass_rsa.pem` asset is gone). Upstream also sends runs without fasp links to the ftp/sra-tools branches per run; that triage is ported as the sratools and FTP fallback rules, on by default (`sra_tools_fallback = true`). |
| Per-run FTP fallback for the aspera method | `sra_fastq_ftp_aspera_fallback` | wget 1.25.0 + gzip 1.14 + coreutils (`envs/gzip-wget.yaml`) | On by default for `download_method = "aspera"` (`sra_tools_fallback = true`): downloads exactly the rows with `fastq_1` set and `fastq_aspera` empty, with the same wget flags/md5 verification and staged corrupt-file repair as `sra_fastq_ftp`. Together with the sratools fallback the runinfo tsv is fully partitioned — every run is downloaded exactly once. |
| Resolved SRA metadata `.unique()` | `sra_run_ownership` + `sra_apply_ownership` | python 3.9.5 (`envs/python39.yaml`) | Port-added dedup rules: overlapping input ids (an experiment plus one of its runs, or overlapping study/experiment ids) resolve to the same ENA run rows. Each run is assigned to the first selected id that resolves it and every per-id runinfo table is filtered to its owned rows, so downloads and samplesheets see each run exactly once (upstream `ch_sra_metadata.unique()`). Shadowed ids produce empty intermediates, which the aggregate rules skip. |
| CHANNEL_SRA_CREATE_CSV + `buildPipelineMap` | `sra_to_samplesheet` | python 3.9.5 (`envs/python39.yaml`) | Ported 1:1 from 2.0.0 `buildPipelineMap`: removed keys (`id`, `md5_1/2`, `single_end`, `fastq_1/2`, `sample_name`, `sample_label`), `sample` = `--sample_names` label or the experiment accession, `fastq_1/2` = `<outdir>/ngs/fastq/<file>` named per the routed branch (ftp/aspera `<prefix>[_1\|_2]`; sratools `<prefix>[_1\|_2].fastq.gz`; fastq-dl `<run>[_1\|_2]`), ENA columns appended, quoted header/values as upstream, and the `--sample_mapping_fields` validation with upstream error text. With `--skip_download` no FastQ exists, so the ENA links are written instead (upstream keeps the metadata channel unchanged). Upstream 2.0.0 `nf_core_pipeline` extras: **mag 5.x** (`sample,run,group,short_reads_1,short_reads_2,short_reads_platform,long_reads,long_reads_platform`; ONT/PacBio rows go to `long_reads`, `group` = study accession or `0`), **detaxizer** (one row per run, `sample` = `<sample>_<run>`, `short_reads_fastq_1/2`, `long_reads_fastq_1`), **viralmetagenome** (`sample` = run accession, `group` = sanitized experiment/label, `fastq_1/2`), plus ampliseq/atacseq/rnaseq/sarek/taxprofiler and the no-extra-column metatdenovo/viralrecon values. |
| `collectFile('samplesheet.csv')` | `combine_samplesheets` | coreutils 9.12 (`envs/coreutils.yaml`) | Gathers the per-id sheets named in `.fetchngs/sra_ids.txt` (the `check_ids` manifest restricted to the selected samples), waits for every `sra_to_samplesheet` instance, then applies `keepHeader: true, sort: true` semantics — header once, value rows sorted (`LC_ALL=C sort`, identical for the ASCII rows). `ngs/samplesheet/samplesheet.csv`. Skipped by a `wc_lines` gate when there are no selected SRA ids (a PRIDE-only run has no sequencing samplesheet). |
| `collectFile('id_mappings.csv')` | `combine_mappings` | coreutils 9.12 (`envs/coreutils.yaml`) | Same manifest gather/sort semantics; `ngs/samplesheet/id_mappings.csv`. |
| MULTIQC_MAPPINGS_CONFIG | `multiqc_mappings_config` | python 3.9.5 (`envs/python39.yaml`) | `multiqc_mappings_config.py` byte-identical to the upstream bin script; reads the `id_mappings.csv` produced by `combine_mappings` (same `sra_ids.txt` gate) and writes `ngs/samplesheet/multiqc_config.yml`. Gated on `sample_mapping_fields` being set (on by default) and selected SRA ids being present. |
| PRIDEPY_STREAMFILESMETADATA (2.0.0) | `pride_files_metadata` | pridepy 0.0.16 (`envs/pridepy.yaml`, full closure pinned; coreutils timeout/mktemp) | One instance per `pride`-group id: `timeout --signal=TERM --kill-after=30s <pride_timeout_seconds>s pridepy stream-files-metadata -a <PXD> -o <tmp>/<PXD>.files.json`, staged in a fresh temp dir after removing any prior output, JSON-validated (`pride_verify_files.py --metadata`), then atomically published under `proteomics/metadata/`. Fails explicitly on empty/invalid output because pridepy exits 0 on request failures (upstream module guard); retries twice like the upstream `withName: 'PRIDEPY_.*'` block. Runs with `--skip_download` too. |
| PRIDEPY_DOWNLOADFILE (2.0.0) | `pride_download` | pridepy 0.0.16 (`envs/pridepy.yaml`, full closure pinned) | One instance per `pride`-group id, skipped with `--skip_download`. Clears any stale `proteomics/files/<PXD>/`, selects categories via `scripts/pride_files_to_download.py` (requested categories plus SDRF; warns for missing categories), stages each file with `timeout ... pridepy download-file-by-name -a <PXD> -f <file> -o <stage> -p ftp`, verifies non-empty plus optional `fileSizeBytes` (PRIDE reports the uncompressed size for gzip files; matching the streamed gzip byte count is accepted after full decompression) and recognised MD5/SHA checksums via `scripts/pride_verify_files.py`, then atomically replaces the project directory. A silent pridepy exit-0 failure or changed project cannot publish/retain stale files. Upstream retries network failures twice and caps PRIDE connections; the port keeps `retries = 2`. |
| softwareVersionsToYAML + `versions.yml` | engine-native export: `oxo-flow report --versions-yml <file> main.oxoflow` | — | oxo-flow exports an nf-core-style `versions.yml` statically from the workflow declarations: one entry per rule (22 rules) with its pinned conda environment spec. Deviation: a standalone CI-diff artifact, not a per-process runtime capture; the topic/plugin machinery has no oxo-flow equivalent. The collected file has no consumer in fetchngs itself. |
| PIPELINE_COMPLETION | `scripts/pipeline_completion.sh` (upstream `workflow.onComplete` / `onError`) | sendmail / mail (host tools) | Script ported with the upstream summary and troubleshooting text. The `[workflow] on_complete` / `on_error` hooks are not declared because engine 0.36 rejects workflow lifecycle hooks on the cluster path (Traitome/oxo-flow#1599); `email` / `email_on_fail` default empty and are unavailable in cluster runs until hooks are supported. |
| publishDir / `--publish_dir_mode` | n/a | — | oxo-flow has no publishDir; outputs are declared directly at their `ngs/…` and `proteomics/…` paths. |

## Changes since the 1.13.0 port

- All sequencing outputs moved under `ngs/` (`ngs/fastq`, `ngs/metadata`,
  `ngs/samplesheet`, `ngs/custom`), the upstream 2.0.0 layout.
- `--skip_fastq_download` renamed to `--skip_download`; with it, metadata,
  the samplesheet and the PRIDE file list are still produced (FastQ columns
  carry ENA links), but nothing is downloaded. The old name is rejected.
- `--nf_core_pipeline mag` writes the mag 5.x columns (short + long reads,
  ONT/PacBio); `detaxizer` and `viralmetagenome` are new targets.
- PRIDE (`PXD…`) ids are routed to new metadata/download rules under
  `proteomics/`, with `--proteomics_file_categories`.
- `--sample_names` is ported (templates, precedence, collisions, report,
  NCBI GEO lookup).
- `--extra_fastqdl_args` passes extra fastq-dl flags.
- ENA metadata fetching now retries damaged/truncated/empty replies and
  fails loudly when ENA lists no runs; `run_accession` is required.
- Link-less runs are routed to sra-tools by default under every method
  (`sra_tools_fallback = true`), matching upstream's per-run `branch`.
- Overlapping input ids (experiment + run, or overlapping studies) are
  deduplicated like upstream `.unique()`; each run is downloaded and
  samplesheeted once.
- `--proteomics_file_categories` is validated at the config boundary
  (including dry-run); the comma list must be unique and in canonical order.
- The sra-tools samplesheet names now match fasterq-dump's actual output
  (`<prefix>_1.fastq.gz` / `<prefix>_2.fastq.gz`), not the 1.13.0 port's
  incorrect `.fastq_1` form.
- Pins updated: Python 3.13.7 for metadata/naming, aspera-cli 4.28.0,
  sra-tools 3.2.1 prefetch/fasterq-dump environments (curl 8.14.1 / pigz 2.8),
  fastq-dl 4.0.1, pridepy 0.0.16, NCBI settings under `ngs/custom`;
  SRA_FASTQ_FTP now requests 1 CPU / 1 GB.
- All rules and gated branches converted from upstream containers to pinned
  conda environments under `envs/` (full closure; no container runtime
  required; the aggregation rules now use `envs/coreutils.yaml` too).
- The fastq-dl rule resolves its output directories to absolute paths before
  the per-run `cd` and clears stale `.fdl_*` temp dirs before each attempt
  (discovered by the new branch test: a relative `out_dir` made the `mv`
  targets resolve under the per-run temp directory).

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

- Cluster runs: the workflow declares no `localrule = true` rules (the
  engine's cluster path rejects local rules; every rule's inputs and outputs
  live on the shared workdir) and does not wire the completion hooks
  (Traitome/oxo-flow#1599). The metadata and download rules contact ENA,
  NCBI, PRIDE and their FTP endpoints from the compute node at runtime; an
  air-gapped cluster cannot run them without an engine local-rule/network
  bridge. Environments are conda specs under `envs/` resolved by content
  hash (`<name>-<sha256(spec)[:8]>`); the bench host builds every spec on the
  login node (env-prebuild) and compute jobs consume the staged prefixes, so
  compute nodes need no registry or channel access. Build the envs on a
  login/build node with `oxo-flow env create` (or `conda env create`) and
  stage the conda env directory for `--skip-env-setup` cluster runs.
- The ids used for per-id expansion must be declared in the matching
  `[[sample_groups]]` source (`sra` / `pride`). `[config] input` is validated
  in full by `check_ids`, but the groups are the effective channel, so keep
  the file and the groups in sync for permanent edits (a `--samples
  @sheet.tsv` override replaces the domain without editing either). The two
  group names are significant — the rules route by `wildcard.group` — so a
  sheet override must also use `sra` and `pride`; keep PXD ids in `pride` and
  SRA/ENA/DDBJ/GEO ids in `sra`.
- The sra-tools, Aspera and fastq-dl download methods are ported as
  when-gated branches (`download_method = "sratools"` / `"aspera"` /
  `"fastq-dl"`). The upstream **per-run** triage is on by default
  (`sra_tools_fallback = true`): under `ftp`/`aspera`, runs whose metadata
  lacks the matching download links go to the FTP/Aspera fallback or to
  sra-tools, matching upstream's `branch`. Setting `sra_tools_fallback =
  false` is an explicit opt-out: such runs are skipped with a warning and
  the samplesheet carries ENA links/blank columns instead of dangling local
  paths (deviation from upstream).
- The `aspera` branch needs outbound internet on the compute nodes at
  runtime (runtime `ascli conf ascp install` of the ascp client and its RSA
  bypass key; concurrent SDK bootstraps are serialized by a directory lock).
  Isolated HPC clusters without direct egress should use `ftp`, `sratools` or
  `fastq-dl`.
- PRIDE network calls are explicitly bounded by `pride_timeout_seconds`
  (default 3600 s per call) because pridepy 0.0.16's HTTP clients omit
  timeouts; all metadata/download responses are staged, validated and
  atomically published. No host-only proxy/cache or internal mirror workaround
  is embedded in this repository; compute nodes still need direct egress to
  the public endpoints listed above (an air-gapped cluster needs an
  out-of-repo network bridge).
- `ngs/sra/` holds the sra-tools prefetch intermediates (upstream leaves
  them unpublished); the raw `<id>.runinfo.tsv` and the ownership-filtered
  `<id>.runinfo_owned.tsv` are kept in `ngs/metadata/` (upstream leaves both
  unpublished) because oxo-flow requires declared outputs for the DAG. `ngs/custom/user-settings.mkfg` is created
  when a sra-tools rule actually runs; upstream creates it whenever any run
  is triaged to sra-tools, which in this port only happens when the
  corresponding branch is enabled.
- Resource labels do not always follow upstream: the port keeps its tuned
  4 h / small-machine values — SRATOOLS_PREFETCH 1 CPU / 2 GB (upstream
  `process_low`: 2 / 12 GB), SRATOOLS_FASTERQDUMP 2 CPUs / 8 GB (upstream
  `process_medium`: 6 / 36 GB / 8 h), ASPERA_CLI 1 CPU / 4 GB (upstream
  6 / 36 GB / 8 h) and FASTQDL 2 CPUs / 12 GB (upstream 6 / 36 GB / 8 h).
  The other rules use the upstream label values, including SRA_FASTQ_FTP's
  1 CPU / 1 GB from 2.0.0.
- Each rule instance processes the runs of one input id sequentially (upstream
  launches one process per run, in parallel). This matters for studies or
  experiments with many runs; `-j` parallelism still applies across input ids.
- PRIDE files are downloaded sequentially within one project (one rule
  instance per PXD id, looping over the selected files) rather than one
  process per file, so the upstream `PRIDEPY_*` `maxForks = 5` parallel
  download cap is not replicated. The retry policy is.
- Download completion manifests: the 11 file-producing download rules
  (`sra_fastq_ftp`, `sra_prefetch`, `sra_fastq_sratools`,
  `sra_fastq_fastqdl`, the fallback/dbGaP twins, `sra_fastq_aspera`,
  `sra_fastq_ftp_aspera_fallback`, `pride_download`) declare a per-instance
  manifest output under `ngs/manifests/<sample>.<rule>.tsv` (PRIDE:
  `proteomics/manifests/<sample>.pride_download.tsv`) instead of
  `output = []`. The produced file set remains data-dependent; the manifest
  is the explicit completion record (`path`, `bytes`, `integrity` token:
  `md5:<hex>`, `vdb-validate`, `vdb-validate+md5`, `size`, or
  `pride-verified`) written atomically only after the whole rule succeeds.
  An unchanged sample is therefore skipped by the engine instead of
  re-executing the shell and re-md5ing every FastQ. Manifest file rows are
  fail-closed on non-empty content (`manifest_add_file` rejects missing or
  zero-byte files; rules also reject empty FastQ/run-info/run-mergers outputs
  before moving them into place). A failed run removes the previous manifest
  (and its temp file) at start and leaves no new manifest or orphan temp file
  behind, including failures during rule setup before the download begins.
  Header-write failures (including partial writes) fail `manifest_begin`
  closed; fatal signal termination that bypasses shell EXIT traps (e.g.
  SIGXFSZ under `RLIMIT_FSIZE`) is outside this cleanup contract.
  `--rerun` still re-executes the shell, re-verifies/repairs every
  file through the existing md5/vdb-validate checks, and rewrites the
  manifest. A rule that legitimately selects or produces no files writes a
  header-only manifest (done, nothing to do), distinguishing it from a
  never-run rule. The paths and tokens are documented in
  `scripts/download_manifest.sh`.
- All inline rule shells and the shared download helper scripts
  (`sra_prefetch_runs.sh`, `sra_fastq_sratools_runs.sh`,
  `sra_fastq_ftp_aspera_runs.sh`) run under `set -euo pipefail`; helper
  lookups for a missing mapping/column treat the expected no-match as an
  empty value rather than a pipeline failure (`sample_name_prefix.sh`,
  `runinfo_columns.sh`).
- `--sample_names` validation and resolution run after the ENA metadata fetch
  (upstream validates the file at pipeline start), but before any FastQ
  download. `ngs/metadata/sample_names.tsv` is a port-side run mapping; the
  upstream report is byte-compatible in shape and content.
- Changing the selected samples while reusing the same `out_dir` requires
  `--rerun`: oxo-flow deliberately exempts its injected `samples_list` from
  checkpoint invalidation (the engine prints the same advice), so a plain
  resume keeps the previous run's aggregate outputs and internal
  `.fetchngs/` manifests. A fresh `out_dir` also works.
- The auto-created samplesheet should be double-checked before downstream use
  (the upstream `sraCurateSamplesheetWarn` end-of-run note): public databases
  don't reliably hold information such as strandedness or controls, and all
  sample metadata from the ENA is appended as additional columns to help
  manual curation.
- The nf-core boilerplate (`versions.yml` collection) is covered by the
  engine-native export (`oxo-flow report --versions-yml <file> main.oxoflow`),
  not by a runtime rule.

## Test

```bash
bash test/run.sh
```

The script is a real gate (the CI runs the same one on every push with
oxo-flow 0.36.1): `oxo-flow validate`, `oxo-flow lint`, the offline helper
unit tests (`test/test_scripts.py`, including the upstream 2.0.0
`sra_ids_to_runinfo.py --self-test` / `sra_ncbi_lookup.py --self-test`),
the offline env-pin/container sweep (`test/env_pin_audit.py`: every
`envs/*.yaml` name/channels/exact pins/full closure, every rule has a conda
env whose pins cover its required tool packages (including helper-script
`grep`/`sed`/`coreutils` use), no container directive remains;
`RUN_ENV_SOLVE=1` additionally resolves every spec for linux-64/glibc 2.28),
the executed branch suites
(`test/test_branches_download.py`, `test/test_branches_tools.py`,
`test/test_branches_flow.py`, `test/test_branches_samplesheet.py` with
`test/port_testlib.py`: real rendered rule shells run offline with
deterministic fixtures and stubbed network tools for FTP/sra-tools/Aspera/
fastq-dl, fallback and dbGaP branches, `skip_download`, `--sample_names`,
PRIDE, all `nf_core_pipeline` targets, error/failure branches, rerun/stale
cleanup, Aspera `GEM_HOME` preservation/prefix-fallback regression and
concurrent SDK-bootstrap lock, PRIDE stale/metadata/checksum/timeout checks,
fallback opt-out samplesheet links, per-rule completion-manifest content
(paths, byte sizes, integrity tokens) and stale-manifest removal on failure,
including early setup-failure cleanup before the download starts, zero-byte/
missing FastQ/run-info/mergers rejection, cached zero-byte FTP/Aspera
re-download and empty ascp-output guards, manifest header-write failure
cleanup, header-only manifests for empty selections, and mutation self-tests
that restore the old fallback/wget/checksum/timeout/lockless or
non-empty-check behavior), `test/test_manifest_contract.py` (static
rule/output + helper-script manifest wiring, required `--manifest` failure
branches, atomic helper finish/failure cleanup, non-empty file-entry and
header-write failure contracts and mutation self-tests reverting the
`output = []`/manifest/`--manifest`/`-s`/header-chain wiring), strict-shell and
lookup-field-union regression tests in `test/test_scripts.py`, workflow/metadata
consistency checks, a
dry-run matrix (default, PRIDE-only, `skip_download`, `sample_names`, all
nf_core pipelines, sratools, aspera, fastq-dl + extra args, sratools
fallback on/off, dbGaP), a debug-output
wildcard check, static guards for cluster-path compatibility (no `localrule
= true`, no lifecycle/exec hooks, every dry-run rule reports `env=conda`),
no `SCI-AGG-RACE`/`SCI-PIPE-FAIL-DISABLED` preflight warnings, manifest
outputs in every download dry-run, and the completion-notification script
contract. The suite needs only
`oxo-flow` on `PATH`; it does not build conda environments or use the
network (the real tool entry points and every `envs/*.yaml` spec were
verified during conversion inside a linux-64 container: every env was
materialized with the declared hashed name and each tool binary/entry point
was executed; repeats can use `RUN_ENV_SOLVE=1 python3
test/env_pin_audit.py` on any conda host).

## License

Apache-2.0. Copyright (c) 2026 oxo-flow-community. Upstream attribution in
[NOTICE.md](NOTICE.md); the upstream MIT license is included verbatim at
[LICENSE.upstream](LICENSE.upstream).
