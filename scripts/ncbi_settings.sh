#!/usr/bin/env bash
# Shared NCBI settings helper for the sra-tools branches (upstream
# CUSTOM_SRATOOLSNCBISETTINGS, nf-core/fetchngs 2.0.0): one
# ngs/custom/user-settings.mkfg with a GUID and cloud identity reporting,
# published under ngs/custom. The file is created once; concurrent rule
# instances may race on the initial write, but every writer produces the same
# format (only the GUID differs), so the last write wins harmlessly.

ncbi_settings() {
    # $1: ngs/custom directory
    local custom_dir="${1:?custom dir required}"
    local settings="$custom_dir/user-settings.mkfg"
    mkdir -p "$custom_dir"
    if [ ! -s "$settings" ]; then
        local guid
        guid=$(cat /proc/sys/kernel/random/uuid 2>/dev/null || date +%s%N)
        printf '/LIBS/GUID = "%s"\n/libs/cloud/report_instance_identity = "true"\n' "$guid" > "$settings.tmp.$$"
        mv -f "$settings.tmp.$$" "$settings"
    fi
    case "$settings" in
        /*) export NCBI_SETTINGS="$settings" ;;
        *) export NCBI_SETTINGS="$PWD/$settings" ;;
    esac
}
