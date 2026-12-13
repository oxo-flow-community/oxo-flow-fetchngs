#!/usr/bin/env bash
# Shared NCBI settings helper for the sra-tools branches (upstream
# CUSTOM_SRATOOLSNCBISETTINGS, nf-core/fetchngs 2.0.0): one
# ngs/custom/user-settings.mkfg with a GUID and cloud identity reporting,
# published under ngs/custom. Like upstream's detect_ncbi_settings.sh, an
# existing user settings file (discovered with `vdb-config -o n NCBI_SETTINGS`)
# is copied; only when none exists is a fresh GUID settings file written.
# Writes are atomic so concurrent rule instances cannot read a partial file.

ncbi_settings() {
    # $1: ngs/custom directory
    local custom_dir="${1:?custom dir required}"
    local settings="$custom_dir/user-settings.mkfg"
    local tmp="$settings.tmp.$$"
    mkdir -p "$custom_dir"

    local existing=""
    if command -v vdb-config >/dev/null 2>&1; then
        existing=$(vdb-config -o n NCBI_SETTINGS 2>/dev/null | sed 's/[" ]//g' || true)
    fi

    if [ -n "$existing" ] && [ -f "$existing" ]; then
        cp "$existing" "$tmp"
    else
        local guid
        guid=$(cat /proc/sys/kernel/random/uuid 2>/dev/null || date +%s%N)
        printf '/LIBS/GUID = "%s"\n/libs/cloud/report_instance_identity = "true"\n' "$guid" > "$tmp"
    fi
    mv -f "$tmp" "$settings"

    case "$settings" in
        /*) export NCBI_SETTINGS="$settings" ;;
        *) export NCBI_SETTINGS="$PWD/$settings" ;;
    esac
}
