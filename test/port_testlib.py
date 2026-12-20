"""Shared offline test harness for the converted oxo-flow-fetchngs rules.

Runs the real expanded rule shells (rendered by `oxo-flow debug`) against
deterministic fixtures with stubbed network/tool binaries, without conda
environments or internet access.
"""
import contextlib
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OXO = os.environ.get("OXO") or shutil.which("oxo-flow")
MAIN_TEXT = (ROOT / "main.oxoflow").read_text(encoding="utf-8")

# Config edits used to render each branch with `oxo-flow debug`.
EDITS_SRATOOLS = [
    ('download_method = { default = "ftp"', 'download_method = { default = "sratools"'),
]
EDITS_ASPERA = [
    ('download_method = { default = "ftp"', 'download_method = { default = "aspera"'),
]
EDITS_FASTQDL = [
    ('download_method = { default = "ftp"', 'download_method = { default = "fastq-dl"'),
    ('extra_fastqdl_args = ""', 'extra_fastqdl_args = "--protocol https"'),
]
EDITS_FASTQDL_NOARGS = [
    ('download_method = { default = "ftp"', 'download_method = { default = "fastq-dl"'),
]
EDITS_DBGAP_NGC = [
    ('download_method = { default = "ftp"', 'download_method = { default = "sratools"'),
    ('dbgap_key = { default = "", sensitive = true }',
     'dbgap_key = { default = "dummy.ngc", sensitive = true }'),
]
EDITS_DBGAP_JWT = [
    ('download_method = { default = "ftp"', 'download_method = { default = "sratools"'),
    ('dbgap_key = { default = "", sensitive = true }',
     'dbgap_key = { default = "dummy.jwt", sensitive = true }'),
]
EDITS_SKIP = [("skip_download = false", "skip_download = true")]
EDITS_NAMES = [('sample_names = ""', 'sample_names = "test/fixtures/sample_names.csv"')]
EDITS_NOFALLBACK = [("sra_tools_fallback = true", "sra_tools_fallback = false")]


def require_oxo():
    if not OXO:
        raise RuntimeError("oxo-flow not found; set OXO=/path/to/oxo-flow")
    return OXO


def pipeline_edits(pipeline):
    return [(
        'nf_core_pipeline = { default = "",',
        'nf_core_pipeline = { default = "%s",' % pipeline,
    )]


_DEBUG_CACHE = {}


def parse_debug(text):
    """Parse `oxo-flow debug` text output into {rule_instance: shell}."""
    commands = {}
    current = None
    lines = []
    in_shell = False

    def finish():
        nonlocal current, lines
        if current is not None:
            while lines and not lines[-1].strip():
                lines.pop()
            commands[current] = "\n".join(lines)
        current = None
        lines = []

    for line in text.splitlines():
        match = re.match(r"^── Rule: (.+) ──$", line)
        if match:
            finish()
            current = match.group(1)
            in_shell = False
            continue
        if current is None:
            continue
        if line.startswith("  Shell (expanded): "):
            in_shell = True
            lines = [line[len("  Shell (expanded): "):]]
            continue
        if in_shell:
            if re.match(r"^  (?:Description|Outputs|Dependencies|Inputs|When|"
                        r"Resources|Environment|Threads|Memory|Log):", line):
                in_shell = False
                continue
            lines.append(line)
    finish()
    return commands


def _debug_for_text(text):
    oxo = require_oxo()
    tmp = Path(tempfile.mkdtemp(prefix="fetchngs-debug-"))
    try:
        wf = tmp / "main.oxoflow"
        wf.write_text(text, encoding="utf-8")
        os.symlink(ROOT / "scripts", tmp / "scripts")
        os.symlink(ROOT / "test", tmp / "test")
        proc = subprocess.run(
            [oxo, "debug", str(wf)], cwd=tmp, capture_output=True, text=True, timeout=120
        )
        if proc.returncode != 0:
            raise AssertionError("debug failed: %s\n%s" % (proc.stderr[-1000:], proc.stdout[-1000:]))
        return parse_debug(proc.stdout + proc.stderr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def debug_commands(edits=()):
    """Render expanded commands for a config branch; cached per edit set."""
    key = tuple(edits)
    if key in _DEBUG_CACHE:
        return _DEBUG_CACHE[key]
    text = MAIN_TEXT
    for old, new in edits:
        if old not in text:
            raise AssertionError("config edit target not found: %r" % old)
        text = text.replace(old, new)
    commands = _debug_for_text(text)
    _DEBUG_CACHE[key] = commands
    return commands


def debug_commands_mutated(replacements=()):
    """Render commands from a mutated copy of the workflow (mutation tests)."""
    text = MAIN_TEXT
    for old, new in replacements:
        if old not in text:
            raise AssertionError("mutation target not found: %r" % old)
        text = text.replace(old, new, 1)
    return _debug_for_text(text)


_PYTHON_SHIM = '''#!/bin/sh
exec "%s" "$@"
''' % sys.executable.replace('"', '\\"')

_MD5SUM_SHIM = r'''#!/usr/bin/env python3
import hashlib, sys
args = sys.argv[1:]
if "-c" in args:
    idx = args.index("-c")
    target = args[idx + 1]
    stream = sys.stdin if target == "-" else open(target, encoding="utf-8")
    bad = False
    for line in stream:
        line = line.rstrip("\n")
        if not line:
            continue
        parts = line.split(None, 1)
        expected = parts[0]
        name = parts[1].lstrip(" *") if len(parts) > 1 else ""
        try:
            with open(name, "rb") as fh:
                actual = hashlib.md5(fh.read()).hexdigest()
        except OSError:
            print("%s: FAILED open or read" % name)
            bad = True
            continue
        if actual == expected:
            print("%s: OK" % name)
        else:
            print("%s: FAILED" % name)
            bad = True
    sys.exit(1 if bad else 0)
files = [a for a in args if not a.startswith("-")]
if not files:
    print(hashlib.md5(sys.stdin.buffer.read()).hexdigest() + "  -")
else:
    for name in files:
        with open(name, "rb") as fh:
            print(hashlib.md5(fh.read()).hexdigest() + "  " + name)
'''


_TIMEOUT_STUB = r'''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
log = os.environ.get("STUB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tool": "timeout", "argv": argv}) + "\n")
if os.environ.get("STUB_TIMEOUT_FAIL") == "1":
    print("timeout: simulated timeout", file=sys.stderr)
    sys.exit(124)
i = 0
while i < len(argv):
    a = argv[i]
    if a in ("--signal", "--kill-after", "-s", "-k"):
        i += 2
        continue
    if a.startswith("-"):
        i += 1
        continue
    break
if i >= len(argv) or i + 1 >= len(argv):
    print("timeout stub: missing duration/command", file=sys.stderr)
    sys.exit(125)
cmd = argv[i + 1:]
os.execvp(cmd[0], cmd)
'''


def write_stub(bin_dir, name, body, interpreter="python3"):
    path = Path(bin_dir) / name
    if body.startswith("#!"):
        path.write_text(body, encoding="utf-8")
    else:
        path.write_text("#!/usr/bin/env %s\n%s" % (interpreter, body), encoding="utf-8")
    path.chmod(0o755)
    return path


@contextlib.contextmanager
def test_workdir():
    tmp = Path(tempfile.mkdtemp(prefix="fetchngs-branch-"))
    try:
        (tmp / "bin").mkdir()
        (tmp / "home").mkdir()
        os.symlink(ROOT / "scripts", tmp / "scripts")
        shutil.copytree(ROOT / "test" / "fixtures", tmp / "test" / "fixtures")
        # oxo-flow creates parent directories of declared outputs before a rule
        # runs; mirror that here so rule shells match engine execution.
        for rel in (
            "results/pipeline_info", "results/ngs/metadata", "results/ngs/fastq",
            "results/ngs/samplesheet", "results/ngs/sra", "results/ngs/custom",
            "results/proteomics/metadata", "results/proteomics/files", ".fetchngs",
        ):
            (tmp / rel).mkdir(parents=True, exist_ok=True)
        (tmp / "bin" / "python").write_text(_PYTHON_SHIM, encoding="utf-8")
        (tmp / "bin" / "python").chmod(0o755)
        (tmp / "bin" / "python3").write_text(_PYTHON_SHIM, encoding="utf-8")
        (tmp / "bin" / "python3").chmod(0o755)
        (tmp / "bin" / "md5sum").write_text(_MD5SUM_SHIM, encoding="utf-8")
        (tmp / "bin" / "md5sum").chmod(0o755)
        (tmp / "bin" / "timeout").write_text(_TIMEOUT_STUB, encoding="utf-8")
        (tmp / "bin" / "timeout").chmod(0o755)
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rule_env(tmp, env_extra=None):
    env = dict(os.environ)
    env["PATH"] = str(tmp / "bin") + os.pathsep + env.get("PATH", "")
    env["HOME"] = str(tmp / "home")
    env["LC_ALL"] = "C"
    env["STUB_LOG"] = str(tmp / "calls.jsonl")
    if env_extra:
        for key, value in env_extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    return env


def run_rule(tmp, command, env_extra=None, timeout=120):
    env = rule_env(tmp, env_extra)
    return subprocess.run(
        ["bash", "-c", command], cwd=tmp, env=env,
        capture_output=True, text=True, timeout=timeout,
    )


def clear_calls(tmp):
    try:
        (Path(tmp) / "calls.jsonl").unlink()
    except FileNotFoundError:
        pass


def read_calls(tmp, tool=None):
    path = tmp / "calls.jsonl"
    if not path.exists():
        return []
    calls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if tool is None or entry.get("tool") == tool:
            calls.append(entry)
    return calls


def payload_for(url):
    """Deterministic file payload for a download URL / path."""
    base = url.split(";")[0].rstrip("/").split("/")[-1]
    return ("PAYLOAD:" + base + "\n").encode()


def md5_hex(data):
    return hashlib.md5(data).hexdigest()


def write_tsv(path, rows, header):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in header})
    return path


def write_runinfo_owned(tmp, sample, rows, header):
    return write_tsv(
        Path(tmp) / "results" / "ngs" / "metadata" / ("%s.runinfo_owned.tsv" % sample),
        rows, header,
    )


DOWNLOAD_HEADER = [
    "id", "run_accession", "experiment_accession", "sample_accession",
    "library_layout", "instrument_platform", "scientific_name",
    "fastq_1", "fastq_2", "md5_1", "md5_2", "single_end", "fastq_aspera",
]


def download_row(**overrides):
    row = {key: "" for key in DOWNLOAD_HEADER}
    row.update({
        "id": "SRX1_SRR1",
        "run_accession": "SRR1",
        "experiment_accession": "SRX1",
        "sample_accession": "SAMN1",
        "library_layout": "PAIRED",
        "instrument_platform": "ILLUMINA",
        "scientific_name": "Homo sapiens",
    })
    row.update(overrides)
    return row


def write_json_stub(bin_dir, name, body):
    return write_stub(bin_dir, name, body, interpreter="python3")
