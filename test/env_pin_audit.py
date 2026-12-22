#!/usr/bin/env python3
"""Offline env-pin / closure / container-directive audit for oxo-flow-fetchngs.

Static checks always run.  The linux-64 / glibc 2.28 solve is opt-in via
RUN_ENV_SOLVE=1 (needs conda + channel egress); it is run locally by the
converter, not in CI.

Checks:
  * every envs/*.yaml: name == stem, allowed channels only, exact
    `name=version` pins, no pip/VCS/URL/local-installer dependencies
  * every rule in main.oxoflow declares a conda env; referenced == present;
    each rule maps to the expected env (tool -> real package) and the env
    pins every tool/helper package the rule invokes (grep/sed/coreutils/...)
  * python-invoking rules have a direct python pin in their env
  * key direct + transitive closure pins are present (full closure)
  * no docker/singularity/container directive, registry reference or
    repo-local helper bundle remains in the workflow, envs or scripts
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit(
        "env_pin_audit.py requires Python >= 3.11 (tomllib); found Python %s"
        % sys.version.split()[0]
    )

ROOT = Path(__file__).resolve().parents[1]
ENVS = ROOT / "envs"
MAIN = ROOT / "main.oxoflow"

ALLOWED_CHANNELS = {"conda-forge", "bioconda", "nodefaults"}
PIN_RE = re.compile(
    r"^(?:[A-Za-z0-9_.-]+::)?[A-Za-z0-9_.+-]+=[0-9][A-Za-z0-9_.+-]*$"
)

RULE_ENV = {
    "check_ids": "python313",
    "sra_ids_to_runinfo": "python313",
    "sra_runinfo_to_ftp": "python39",
    "sra_run_ownership": "python39",
    "sra_apply_ownership": "python39",
    "sra_sample_names": "python313",
    "sra_fastq_ftp": "gzip-wget",
    "sra_prefetch": "sra-tools-curl",
    "sra_fastq_sratools": "sra-tools-pigz",
    "sra_fastq_fastqdl": "fastq-dl",
    "sra_prefetch_fallback": "sra-tools-curl",
    "sra_fastq_sratools_fallback": "sra-tools-pigz",
    "sra_prefetch_dbgap": "sra-tools-curl",
    "sra_fastq_sratools_dbgap": "sra-tools-pigz",
    "sra_fastq_aspera": "aspera-cli",
    "sra_fastq_ftp_aspera_fallback": "gzip-wget",
    "sra_to_samplesheet": "python39",
    "combine_samplesheets": "coreutils",
    "combine_mappings": "coreutils",
    "multiqc_mappings_config": "python39",
    "pride_files_metadata": "pridepy",
    "pride_download": "pridepy",
}

# Direct tools plus important transitive closure pins seeded from the
# upstream nf-core/fetchngs 2.0.0 module environment.yml / conda-lock files
# (and the solved linux-64 closure).  These guard against a spec drifting
# back to direct-only or losing a pinned closure member.
REQUIRED_PINS = {
    "python313": {
        "python": "3.13.7", "coreutils": "9.12", "sed": "4.10",
        "openssl": "3.6.5", "libsqlite": "3.55.0", "pip": "26.3.1",
    },
    "python39": {
        "python": "3.9.5", "pip": "25.2", "openssl": "1.1.1w",
        "libsqlite": "3.46.0",
    },
    "gzip-wget": {
        "gzip": "1.14", "wget": "1.25.0", "coreutils": "9.12",
        "grep": "3.12", "openssl": "3.6.5", "libidn2": "2.3.8",
    },
    "sra-tools-curl": {
        "sra-tools": "3.2.1", "curl": "8.14.1", "ncbi-vdb": "3.4.1",
        "coreutils": "9.12", "grep": "3.12", "sed": "4.10",
        "libcurl": "8.14.1", "openssl": "3.6.5", "perl-alien-build": "2.88",
        "perl-xml-libxml": "2.0210",
    },
    "sra-tools-pigz": {
        "sra-tools": "3.2.1", "pigz": "2.8", "ncbi-vdb": "3.4.1",
        "coreutils": "9.12", "grep": "3.12", "sed": "4.10",
        "curl": "8.23.0", "openssl": "3.6.5", "perl-xml-libxml": "2.0210",
    },
    "fastq-dl": {
        "fastq-dl": "4.0.1", "python": "3.13.16", "pysradb": "2.5.1",
        "sracha": "0.7.1", "rich-click": "1.9.9", "wget": "1.25.0",
        "requests": "2.34.2", "urllib3": "2.8.0", "lxml": "6.1.3",
        "pandas": "3.0.6", "numpy": "2.5.4", "coreutils": "9.12",
        "grep": "3.12",
    },
    "aspera-cli": {
        "aspera-cli": "4.28.0", "ruby": "4.0.10", "coreutils": "9.12",
        "findutils": "4.10.0", "grep": "3.12", "openssl": "3.6.5",
        "yaml": "0.2.7",
    },
    "pridepy": {
        "pridepy": "0.0.16", "python": "3.15.2", "httpx": "0.27.2",
        "httpcore": "1.0.9", "boto3": "1.44.15", "botocore": "1.44.15",
        "s3transfer": "0.19.3", "requests": "2.34.2", "urllib3": "2.8.0",
        "ratelimit": "2.2.1", "click": "8.5.1", "coreutils": "9.12",
    },
    "coreutils": {
        "coreutils": "9.12", "libgcc": "16.2.0", "libgomp": "16.2.0",
    },
}

# Shell/tool binaries each rule invokes (directly or through its sourced
# helper scripts: sample_name_prefix.sh / runinfo_columns.sh / ncbi_settings.sh
# use grep+coreutils; prefetch helpers use grep/sed/coreutils).  The env must
# provide these packages so rules are hermetic on a minimal compute node.
RULE_REQUIRED_PACKAGES = {
    "check_ids": {"python"},
    "sra_ids_to_runinfo": {"python", "coreutils", "sed"},
    "sra_runinfo_to_ftp": {"python"},
    "sra_run_ownership": {"python"},
    "sra_apply_ownership": {"python"},
    "sra_sample_names": {"python", "coreutils"},
    "sra_fastq_ftp": {"wget", "gzip", "coreutils", "grep"},
    "sra_prefetch": {"sra-tools", "curl", "coreutils", "grep", "sed"},
    "sra_fastq_sratools": {"sra-tools", "pigz", "coreutils", "grep", "sed"},
    "sra_fastq_fastqdl": {"fastq-dl", "coreutils", "grep"},
    "sra_prefetch_fallback": {"sra-tools", "curl", "coreutils", "grep", "sed"},
    "sra_fastq_sratools_fallback": {"sra-tools", "pigz", "coreutils", "grep", "sed"},
    "sra_prefetch_dbgap": {"sra-tools", "curl", "coreutils", "grep", "sed"},
    "sra_fastq_sratools_dbgap": {"sra-tools", "pigz", "coreutils", "grep", "sed"},
    "sra_fastq_aspera": {"aspera-cli", "coreutils", "findutils", "grep"},
    "sra_fastq_ftp_aspera_fallback": {"wget", "gzip", "coreutils", "grep"},
    "sra_to_samplesheet": {"python"},
    "combine_samplesheets": {"coreutils"},
    "combine_mappings": {"coreutils"},
    "multiqc_mappings_config": {"python"},
    "pride_files_metadata": {"pridepy", "coreutils"},
    "pride_download": {"pridepy", "coreutils"},
}


def parse_env(path):
    text = path.read_text(encoding="utf-8")
    name = None
    channels, deps = [], []
    section = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        s = line.strip()
        if not s:
            continue
        if not line.startswith((" ", "\t")):
            if s.startswith("name:"):
                name = s.split(":", 1)[1].strip().strip("'\"")
                section = None
            elif s == "channels:":
                section = "channels"
            elif s == "dependencies:":
                section = "dependencies"
            else:
                section = None
            continue
        if section == "channels" and s.startswith("- "):
            channels.append(s[2:].strip())
        elif section == "dependencies" and s.startswith("- "):
            deps.append(s[2:].strip().strip("'\""))
    return name, channels, deps, text


def rule_uses_python(rule):
    if rule.get("script"):
        return True
    for line in (rule.get("shell") or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            continue
        if re.search(r"(^|[;&|(]\s*|\$\()\s*python3?\s", s):
            return True
    return False


def main():
    errors = []
    env_files = sorted(ENVS.glob("*.yaml"))
    if not env_files:
        errors.append("no envs/*.yaml specs found")
    env_data = {}
    total_pins = 0
    for path in env_files:
        rel = f"envs/{path.name}"
        name, channels, deps, text = parse_env(path)
        env_data[path.stem] = deps
        if name != path.stem:
            errors.append(f"{rel}: name {name!r} != file stem {path.stem!r}")
        if not channels or any(c not in ALLOWED_CHANNELS for c in channels):
            errors.append(f"{rel}: invalid channels {channels}")
        if not deps:
            errors.append(f"{rel}: no dependencies")
        lowered = text.lower()
        for banned in ("pip:", "git+", "http://", "https://", "file://", "./_tools", "_tools/"):
            if banned in lowered:
                errors.append(f"{rel}: banned dependency source {banned!r}")
        seen = set()
        for dep in deps:
            total_pins += 1
            if not PIN_RE.match(dep):
                errors.append(f"{rel}: dependency not exact-pinned: {dep!r}")
            pkg = dep.split("=")[0].split("::")[-1].lower()
            if pkg in seen:
                errors.append(f"{rel}: duplicate package pin {pkg!r}")
            seen.add(pkg)
        pins = {
            d.split("=")[0].split("::")[-1]: d.split("=", 1)[1]
            for d in deps if "=" in d
        }
        for pkg, ver in REQUIRED_PINS.get(path.stem, {}).items():
            if pins.get(pkg) != ver:
                errors.append(f"{rel}: expected {pkg}={ver}, found {pins.get(pkg)!r}")

    if (ROOT / "envs" / "_tools").exists():
        errors.append("envs/_tools exists: repo-local helper installers need a helper-bundle-sha256")

    workflow = tomllib.loads(MAIN.read_text(encoding="utf-8"))
    rules = workflow.get("rules", [])
    referenced = set()
    seen_rules = set()
    for rule in rules:
        name = rule.get("name")
        seen_rules.add(name)
        env = (rule.get("environment") or {}).get("conda")
        if not env:
            errors.append(f"rule {name}: no conda environment declared")
            continue
        if not (env.startswith("envs/") and env.endswith(".yaml")):
            errors.append(f"rule {name}: unexpected env path {env!r}")
            continue
        referenced.add(env)
        stem = env[len("envs/"):-len(".yaml")]
        expected = RULE_ENV.get(name)
        if expected and stem != expected:
            errors.append(f"rule {name}: env {stem!r} != expected {expected!r}")
        if rule_uses_python(rule):
            pins = {
                d.split("=")[0].split("::")[-1]
                for d in env_data.get(stem, []) if "=" in d
            }
            if "python" not in pins:
                errors.append(f"rule {name}: uses python but {env} has no direct python pin")
        env_pkgs = {
            d.split("=")[0].split("::")[-1]
            for d in env_data.get(stem, []) if "=" in d
        }
        missing_tools = sorted(RULE_REQUIRED_PACKAGES.get(name, set()) - env_pkgs)
        if missing_tools:
            errors.append(
                f"rule {name}: env {stem} lacks required tool packages {missing_tools}"
            )
        env_conda = (rule.get("environment") or {}).get("conda")
        if env_conda and "docker" in (rule.get("environment") or {}):
            errors.append(f"rule {name}: still has a container environment")

    extra_rules = set(RULE_ENV) - seen_rules
    if extra_rules:
        errors.append(f"expected rules missing from workflow: {sorted(extra_rules)}")
    missing_rules = seen_rules - set(RULE_ENV)
    if missing_rules:
        errors.append(f"rules without an expected env mapping: {sorted(missing_rules)}")
    env_set = {f"envs/{p.name}" for p in env_files}
    if referenced != env_set:
        errors.append(
            f"env reference mismatch: unused={sorted(env_set - referenced)} "
            f"missing={sorted(referenced - env_set)}"
        )

    # Container directive / registry / helper sweep over workflow + envs + scripts.
    container_patterns = [
        re.compile(r"(?m)^\s*(?:docker|singularity|container)\s*[:=]"),
        re.compile(r"docker://"),
        re.compile(r"singularity\s*[:=]"),
        re.compile(r"\b(?:quay\.io|biocontainers|wave\.seqera)\b"),
    ]
    sweep_files = [MAIN] + sorted(ENVS.glob("*.yaml")) + sorted((ROOT / "scripts").glob("*"))
    for path in sweep_files:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pat in container_patterns:
            if pat.search(text):
                errors.append(f"container directive/reference {pat.pattern!r} in {path.relative_to(ROOT)}")

    solve_note = "solve not requested (RUN_ENV_SOLVE!=1)"
    if os.environ.get("RUN_ENV_SOLVE") == "1":
        for path in env_files:
            deps = env_data[path.stem]
            cmd = [
                "conda", "create", "-p", f"/tmp/fetchngs-solve-{path.stem}", "--dry-run",
                "--json", "--platform", "linux-64", "--override-channels",
                "-c", "conda-forge", "-c", "bioconda", *deps,
            ]
            env = dict(os.environ, CONDA_SUBDIR="linux-64", CONDA_OVERRIDE_GLIBC="2.28")
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=1800)
            if proc.returncode != 0:
                errors.append(f"{path.name}: linux-64 solve failed: {proc.stderr[-800:]}")
                continue
            data = json.loads(proc.stdout)
            solved = {a["name"]: a["version"] for a in data.get("actions", {}).get("LINK", [])}
            pins = {
                d.split("=", 1)[0].split("::")[-1]: d.split("=", 1)[1]
                for d in deps if "=" in d
            }
            missing = sorted(set(pins) - set(solved))
            extra = sorted(set(solved) - set(pins))
            mismatch = sorted(
                f"{k}: {pins[k]} != {solved[k]}"
                for k in set(pins) & set(solved) if pins[k] != solved[k]
            )
            if missing or extra or mismatch:
                errors.append(
                    f"{path.name}: solve closure differs: missing={missing} "
                    f"extra={extra} mismatch={mismatch[:5]}"
                )
            else:
                print(f"  solve OK {path.name}: {len(solved)} packages, exact closure")
        solve_note = "linux-64/glibc-2.28 solve verified for all specs"

    if errors:
        for error in errors:
            print("FAIL:", error)
        return 1
    per_env = ", ".join(f"{p.stem}={len(env_data[p.stem])}" for p in env_files)
    print(
        f"PASS env-pin audit: {len(env_files)} specs, {len(rules)} rules, "
        f"{total_pins} exact conda pins ({per_env}); all deps exact-pinned, "
        f"key direct+closure pins and required tool packages verified, "
        f"every rule has a conda env, "
        f"0 container directives/references; {solve_note}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
