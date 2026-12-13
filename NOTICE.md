oxo-flow-fetchngs
Copyright (c) 2026 oxo-flow-community

This pipeline is a port of nf-core/fetchngs
(https://github.com/nf-core/fetchngs), version 2.0.0 (commit
a41a9e370a3731188c713ac1a374ea10084f2491), whose LICENSE at the ported tag
records the copyright holder as "The nf-core/fetchngs team". The named
individual authors Harshil Patel, Moritz E. Beber and Jose
Espinosa-Carrasco are retained here as attribution: they are the copyright
holders recorded in upstream's LICENSE for releases up to 1.12.0.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

---------------------------------------------------------------------
Upstream license

This port is derived from nf-core/fetchngs under the MIT license.
The upstream LICENSE is included **verbatim** in this repository at
LICENSE.upstream — fetched from the upstream repository at the ported
2.0.0 tag (blob 9797c0342aee91c241ef77376928e3ac3194e38d). (Apache-2.0
§4(d): attribution notices from the Source form must be retained.)

The helper scripts in scripts/ are copies of files distributed
with nf-core/fetchngs (MIT license, The nf-core/fetchngs team):
  - sra_ids_to_runinfo.py      (bin/, 2.0.0 ENA retry/empty-reply handling)
  - sra_runinfo_to_ftp.py      (bin/)
  - multiqc_mappings_config.py (bin/)
  - sra_ncbi_lookup.py         (bin/, 2.0.0 NCBI GEO lookup used by --sample_names)

port-side implementations of upstream Groovy logic (not verbatim copies):
  - sample_names.py            (resolveSampleNames + sampleName* helpers and the
                                PIPELINE_INITIALISATION checks of
                                subworkflows/local/sra_fetch_fastq/main.nf and
                                utils_nfcore_fetchngs_pipeline/main.nf)
  - sra_to_samplesheet.py      (buildPipelineMap of
                                subworkflows/local/channel_sra_create_csv/main.nf)
  - pride_files_to_download.py (filesToDownload / categoryOf of
                                subworkflows/local/pride_fetch/main.nf)
  - check_ids.py               (assets/schema_input.json patterns and the
                                PIPELINE_INITIALISATION field checks)
  - run_ownership.py / apply_ownership.py (ch_sra_metadata.unique() dedup)
  - runinfo_columns.sh, ncbi_settings.sh, sample_name_prefix.sh (shared
                                rule-shell helpers)
