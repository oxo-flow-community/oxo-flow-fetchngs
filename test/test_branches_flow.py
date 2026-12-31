#!/usr/bin/env python3
"""Executed offline tests for PRIDE, sample_names, aggregates, gates and mutation."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import port_testlib as T  # noqa: E402

PRIDEPY_STUB = r'''
import hashlib, json, os, sys
argv = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'tool': 'pridepy', 'argv': argv}) + '\n')
if os.environ.get('PRIDE_NO_WRITE') == '1':
    sys.exit(0)
if argv[0] == 'stream-files-metadata':
    a = argv[argv.index('-a') + 1]
    o = argv[argv.index('-o') + 1]
    if os.environ.get('PRIDE_EMPTY') == '1':
        open(o, 'w').close()
        sys.exit(0)
    if os.environ.get('PRIDE_INVALID') == '1':
        open(o, 'w', encoding='utf-8').write('not json\n')
        sys.exit(0)
    if os.environ.get('PRIDE_ALT') == '1':
        records = [
            {'fileName': 'b.mgf', 'fileCategory': {'value': 'PEAK'}},
            {'fileName': 'c.sdrf.tsv', 'fileCategory': {'value': 'EXPERIMENTAL DESIGN'}},
        ]
    elif os.environ.get('PRIDE_NO_SELECTED') == '1':
        records = [
            {'fileName': 'z.bin', 'fileCategory': {'value': 'OTHER'}},
        ]
    else:
        records = [
            {'fileName': 'a.raw', 'fileCategory': {'value': 'RAW'}},
            {'fileName': 'b.mgf', 'fileCategory': {'value': 'PEAK'}},
            {'fileName': 'c.sdrf.tsv', 'fileCategory': {'value': 'EXPERIMENTAL DESIGN'}},
        ]
    if os.environ.get('PRIDE_WITH_CHECKSUMS') == '1':
        for record in records:
            data = ('PRIDE:' + record['fileName']).encode()
            record['fileSizeBytes'] = len(data)
            if os.environ.get('PRIDE_BAD_CHECKSUM') == '1':
                record['checksum'] = '0' * 32
            else:
                record['checksum'] = hashlib.md5(data).hexdigest()
    with open(o, 'w', encoding='utf-8') as fh:
        json.dump(records, fh)
    sys.exit(0)
if argv[0] == 'download-file-by-name':
    f = argv[argv.index('-f') + 1]
    o = argv[argv.index('-o') + 1]
    os.makedirs(o, exist_ok=True)
    with open(os.path.join(o, f), 'w', encoding='utf-8') as fh:
        if os.environ.get('PRIDE_EMPTY') != '1':
            fh.write('PRIDE:' + f)
    sys.exit(0)
sys.exit(2)
'''

RUNINFO_HEADER = [
    "id", "run_accession", "experiment_accession", "sample_accession",
    "secondary_sample_accession", "study_accession", "secondary_study_accession",
    "library_layout", "library_strategy", "instrument_platform",
    "experiment_alias", "run_alias", "sample_alias",
    "scientific_name", "sample_title", "experiment_title", "sample_description",
    "fastq_1", "fastq_2", "md5_1", "md5_2", "single_end", "fastq_aspera",
]


def runinfo_row(**overrides):
    row = {k: "" for k in RUNINFO_HEADER}
    row.update({
        "id": "SRX1_SRR9984183", "run_accession": "SRR9984183",
        "experiment_accession": "SRX1", "sample_accession": "SAMN1",
        "secondary_sample_accession": "SRS1", "study_accession": "PRJNA1",
        "secondary_study_accession": "SRP1", "library_layout": "PAIRED",
        "library_strategy": "RNA-Seq", "instrument_platform": "ILLUMINA",
        "experiment_alias": "SRX1_alias", "run_alias": "SRR9984183_alias",
        "sample_alias": "SAMN1_alias", "sample_description": "desc",
        "scientific_name": "Homo sapiens",
        "fastq_1": "ftp://example/SRR9984183_1.fastq.gz",
        "fastq_2": "ftp://example/SRR9984183_2.fastq.gz",
        "md5_1": "a" * 32, "md5_2": "b" * 32, "single_end": "false",
        "fastq_aspera": "fasp.example:/v/SRR9984183_1.fastq.gz;fasp.example:/v/SRR9984183_2.fastq.gz",
    })
    row.update(overrides)
    return row


def dry_run(*args):
    proc = subprocess.run(
        [T.require_oxo(), "dry-run", "main.oxoflow", *args],
        cwd=T.ROOT, capture_output=True, text=True, timeout=120,
    )
    return proc, proc.stdout + proc.stderr


def plan_rules(text):
    return set(__import__("re").findall(r"^\s+\d+\.\s+(\S+)\s+\[run", text, __import__("re").M))


class PrideBranchTest(unittest.TestCase):
    def install_stub(self, tmp):
        T.write_stub(tmp / "bin", "pridepy", PRIDEPY_STUB)

    def test_pride_metadata_and_download_categories_and_skip(self):
        cmds = T.debug_commands()
        meta_cmd = cmds["pride_files_metadata_pride_PXD000001"]
        dl_cmd = cmds["pride_download_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            result = T.run_rule(tmp, meta_cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            meta = tmp / "results" / "proteomics" / "metadata" / "PXD000001.files.json"
            self.assertEqual(len(json.loads(meta.read_text())), 3)
            self.assertEqual(len(T.read_calls(tmp, "pridepy")), 1)
            result = T.run_rule(tmp, dl_cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            self.assertEqual(sorted(p.name for p in files_dir.iterdir()), ["a.raw", "c.sdrf.tsv"])
            self.assertEqual((files_dir / "a.raw").read_text(), "PRIDE:a.raw")
            manifest = tmp / "results" / "proteomics" / "manifests" / "PXD000001.pride_download.tsv"
            manifest_rows = manifest.read_text().splitlines()
            self.assertEqual(manifest_rows[:3], [
                "# fetchngs download manifest v1",
                "# sample\tPXD000001",
                "path\tbytes\tintegrity",
            ])
            self.assertEqual(
                sorted(tuple(line.split("\t")) for line in manifest_rows[3:]),
                sorted([
                    ("proteomics/files/PXD000001/a.raw", "11", "pride-verified"),
                    ("proteomics/files/PXD000001/c.sdrf.tsv", "16", "pride-verified"),
                ]),
            )
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
            downloads = T.read_calls(tmp, "pridepy")[1:]
            self.assertEqual(len(downloads), 2)
            for call in downloads:
                self.assertIn("-p", call["argv"])
                self.assertEqual(call["argv"][call["argv"].index("-p") + 1], "ftp")
            self.assertFalse((tmp / ".pride_PXD000001.files.txt").exists())

        # RAW,PEAK selects three files (including SDRF).
        edits = [(
            '[config.proteomics_file_categories]\ndefault = "RAW"',
            '[config.proteomics_file_categories]\ndefault = "RAW,PEAK"',
        )]
        cmds2 = T.debug_commands(edits)
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, cmds2["pride_files_metadata_pride_PXD000001"]).returncode, 0)
            result = T.run_rule(tmp, cmds2["pride_download_pride_PXD000001"])
            self.assertEqual(result.returncode, 0, result.stderr)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            self.assertEqual(sorted(p.name for p in files_dir.iterdir()), ["a.raw", "b.mgf", "c.sdrf.tsv"])
            manifest = tmp / "results" / "proteomics" / "manifests" / "PXD000001.pride_download.tsv"
            self.assertEqual(
                sorted(tuple(line.split("\t"))[0] for line in manifest.read_text().splitlines()[3:]),
                [
                    "proteomics/files/PXD000001/a.raw",
                    "proteomics/files/PXD000001/b.mgf",
                    "proteomics/files/PXD000001/c.sdrf.tsv",
                ],
            )
            self.assertEqual(len(T.read_calls(tmp, "pridepy")), 4)

    def test_pride_empty_selection_writes_header_only_manifest(self):
        cmds = T.debug_commands()
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(
                T.run_rule(tmp, cmds["pride_files_metadata_pride_PXD000001"],
                           {"PRIDE_NO_SELECTED": "1"}).returncode, 0
            )
            result = T.run_rule(tmp, cmds["pride_download_pride_PXD000001"])
            self.assertEqual(result.returncode, 0, result.stderr)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            self.assertTrue(files_dir.is_dir())
            self.assertEqual(list(files_dir.iterdir()), [])
            manifest = tmp / "results" / "proteomics" / "manifests" / "PXD000001.pride_download.tsv"
            self.assertEqual(manifest.read_text().splitlines(), [
                "# fetchngs download manifest v1",
                "# sample\tPXD000001",
                "path\tbytes\tintegrity",
            ])

    def test_pride_empty_output_error_branches(self):
        cmds = T.debug_commands()
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            result = T.run_rule(tmp, cmds["pride_files_metadata_pride_PXD000001"], {"PRIDE_EMPTY": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("No file metadata returned", result.stderr)
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, cmds["pride_files_metadata_pride_PXD000001"]).returncode, 0)
            result = T.run_rule(tmp, cmds["pride_download_pride_PXD000001"], {"PRIDE_EMPTY": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("is empty", result.stderr)

    def test_pride_metadata_replaces_stale_and_validates_json(self):
        cmd = T.debug_commands()["pride_files_metadata_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            meta = tmp / "results" / "proteomics" / "metadata" / "PXD000001.files.json"
            meta.write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, cmd, {"PRIDE_NO_WRITE": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(meta.exists(), "failed metadata run left stale output")

            meta.write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                [record["fileName"] for record in json.loads(meta.read_text())],
                ["a.raw", "b.mgf", "c.sdrf.tsv"],
            )

            result = T.run_rule(tmp, cmd, {"PRIDE_ALT": "1"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                [record["fileName"] for record in json.loads(meta.read_text())],
                ["b.mgf", "c.sdrf.tsv"],
            )

            result = T.run_rule(tmp, cmd, {"PRIDE_INVALID": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(meta.exists(), "invalid JSON metadata was published")

        # Mutation self-test: removing the stale-clear line leaves the old
        # metadata file on disk after a failed request (old behavior).
        mutated = T.debug_commands_mutated([
            ("\nrm -f \"$out\"\n", "\n"),
        ])["pride_files_metadata_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            meta = tmp / "results" / "proteomics" / "metadata" / "PXD000001.files.json"
            meta.write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, mutated, {"PRIDE_NO_WRITE": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(meta.exists(), "mutation unexpectedly cleared stale metadata")

    def test_pride_download_stale_changed_project_and_checksums(self):
        cmds = T.debug_commands()
        meta_cmd = cmds["pride_files_metadata_pride_PXD000001"]
        dl_cmd = cmds["pride_download_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            files_dir.mkdir(parents=True, exist_ok=True)
            (files_dir / "a.raw").write_text("STALE", encoding="utf-8")
            (files_dir / "stale.raw").write_text("STALE", encoding="utf-8")
            manifest = tmp / "results" / "proteomics" / "manifests" / "PXD000001.pride_download.tsv"
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            # A silent download failure (pridepy exits 0 without writing) must
            # not pass on the stale a.raw and must clear previous files and
            # the stale completion manifest.
            result = T.run_rule(tmp, dl_cmd, {"PRIDE_NO_WRITE": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(files_dir.exists(), "stale files_dir survived failed download")
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

            result = T.run_rule(tmp, dl_cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in files_dir.iterdir()), ["a.raw", "c.sdrf.tsv"])
            self.assertEqual((files_dir / "a.raw").read_text(), "PRIDE:a.raw")

            # Changed project/file list: old selected files must not survive.
            edits = [(
                '[config.proteomics_file_categories]\ndefault = "RAW"',
                '[config.proteomics_file_categories]\ndefault = "RAW,PEAK"',
            )]
            cmds_peak = T.debug_commands(edits)
            self.assertEqual(
                T.run_rule(tmp, cmds_peak["pride_files_metadata_pride_PXD000001"],
                           {"PRIDE_ALT": "1"}).returncode, 0
            )
            result = T.run_rule(tmp, cmds_peak["pride_download_pride_PXD000001"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in files_dir.iterdir()), ["b.mgf", "c.sdrf.tsv"])

            # Optional metadata size/checksum verification: valid passes;
            # mismatch fails closed and removes the stale directory.
            self.assertEqual(
                T.run_rule(tmp, meta_cmd, {"PRIDE_WITH_CHECKSUMS": "1"}).returncode, 0
            )
            result = T.run_rule(tmp, dl_cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, meta_cmd, {
                "PRIDE_WITH_CHECKSUMS": "1", "PRIDE_BAD_CHECKSUM": "1",
            })
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, dl_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("checksum mismatch", result.stderr)
            self.assertFalse(files_dir.exists())
            self.assertFalse(manifest.exists())
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

            # Mutation self-test: removing the verification step makes the
            # same checksum-mismatched download look successful.
            mutated = T.debug_commands_mutated([(
                '    python scripts/pride_verify_files.py "$json" "$list" "$stage"',
                '    true',
            )])["pride_download_pride_PXD000001"]
            result = T.run_rule(tmp, mutated)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((files_dir / "a.raw").is_file())

        # Mutation self-test: removing the stale-directory clear lets a failed
        # run retain the previous project files on disk.
        mutated_stale = T.debug_commands_mutated([
            ('rm -rf "$files_dir"\n', ": # keep stale files_dir\n"),
        ])["pride_download_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            files_dir.mkdir(parents=True, exist_ok=True)
            (files_dir / "a.raw").write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, mutated_stale, {"PRIDE_NO_WRITE": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((files_dir / "a.raw").is_file())

    def test_pride_download_early_failure_cleanup_and_mutation(self):
        cmds = T.debug_commands()
        meta_cmd = cmds["pride_files_metadata_pride_PXD000001"]
        dl_cmd = cmds["pride_download_pride_PXD000001"]
        manifest_rel = Path("results") / "proteomics" / "manifests" / "PXD000001.pride_download.tsv"

        def stale_manifest(tmp):
            manifest = tmp / manifest_rel
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            return manifest

        # Failure at `mkdir -p "$parent"`: the old manifest was already
        # removed by manifest_begin, and the unpublished temp manifest must
        # still be cleaned up (no orphan .tmp.* and no stale manifest).
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            files_parent = tmp / "results" / "proteomics" / "files"
            files_parent.rmdir()
            files_parent.write_text("blocker\n", encoding="utf-8")
            manifest = stale_manifest(tmp)
            result = T.run_rule(tmp, dl_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(manifest.exists(), "failed run left the old manifest")
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
            self.assertEqual(list(files_parent.parent.glob(".pride_*")), [])

        # Failure at the rule's selection-list mktemp: same cleanup contract.
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            real_mktemp = shutil.which("mktemp")
            self.assertTrue(real_mktemp)
            body = (
                "#!/usr/bin/env bash\n"
                'for arg in "$@"; do\n'
                '    case "$arg" in\n'
                '        *"/.pride_PXD000001.files."*)\n'
                '            echo "mktemp: injected failure" >&2\n'
                '            exit 1\n'
                '            ;;\n'
                '    esac\n'
                'done\n'
                'exec "%s" "$@"\n' % real_mktemp
            )
            T.write_stub(tmp / "bin", "mktemp", body)
            manifest = stale_manifest(tmp)
            files_parent = tmp / "results" / "proteomics" / "files"
            result = T.run_rule(tmp, dl_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mktemp: injected failure", result.stderr)
            self.assertFalse(manifest.exists(), "failed run left the old manifest")
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
            self.assertEqual(list(files_parent.glob(".pride_*")), [])
            self.assertEqual(list(files_parent.parent.glob(".pride_*")), [])

        # Failure in path setup (`dirname` before mkdir/mktemp): same contract.
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            real_dirname = shutil.which("dirname")
            self.assertTrue(real_dirname)
            body = (
                "#!/usr/bin/env bash\n"
                'for arg in "$@"; do\n'
                '    case "$arg" in\n'
                '        */files/*)\n'
                '            echo "dirname: injected failure" >&2\n'
                '            exit 1\n'
                '            ;;\n'
                '    esac\n'
                'done\n'
                'exec "%s" "$@"\n' % real_dirname
            )
            T.write_stub(tmp / "bin", "dirname", body)
            manifest = stale_manifest(tmp)
            result = T.run_rule(tmp, dl_cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("dirname: injected failure", result.stderr)
            self.assertFalse(manifest.exists(), "failed run left the old manifest")
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
            self.assertEqual(list((tmp / "results" / "proteomics").glob(".pride_*")), [])

        # Mutation self-test: restoring the old ordering (trap installed after
        # mktemp) leaks the temp manifest on the same mkdir failure, showing
        # the executed assertions above catch the regression.
        early = (
            'manifest_begin "{output[0]}" "{sample}"\n'
            "# Install cleanup before setup work: failures between manifest_begin (which\n"
            "# removes the old published manifest) and the download must still remove the\n"
            "# unpublished temp manifest (plus any list/stage paths).\n"
            "trap cleanup_download EXIT\n"
            "wd=$(pwd)\n"
        )
        old_early = (
            'manifest_begin "{output[0]}" "{sample}"\n'
            "wd=$(pwd)\n"
        )
        late = (
            'parent=$(dirname "$files_dir")\n'
            'mkdir -p "$parent"\n'
            'list=$(mktemp "$parent/.pride_{sample}.files.XXXXXX")\n'
        )
        old_late = late + "trap cleanup_download EXIT\n"
        mutated = T.debug_commands_mutated([
            (early, old_early),
            (late, old_late),
        ])["pride_download_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            files_parent = tmp / "results" / "proteomics" / "files"
            files_parent.rmdir()
            files_parent.write_text("blocker\n", encoding="utf-8")
            manifest = stale_manifest(tmp)
            result = T.run_rule(tmp, mutated)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(manifest.exists())
            self.assertNotEqual(
                list(manifest.parent.glob("*.tmp.*")), [],
                "old ordering did not reproduce the leaked temp manifest",
            )

    def test_pride_download_header_write_failures_and_mutation(self):
        cmds = T.debug_commands()
        meta_cmd = cmds["pride_files_metadata_pride_PXD000001"]
        dl_cmd = cmds["pride_download_pride_PXD000001"]
        shim = r'''printf() {
    local fmt="${1:-}"
    local line=""
    case "$fmt" in
        '# fetchngs download manifest v1\n') line=1 ;;
        '# sample\t%s\n') line=2 ;;
        'path\tbytes\tintegrity\n') line=3 ;;
    esac
    if [ -n "$line" ] && { [ "${FAIL_HEADER:-}" = "$line" ] || [ "${FAIL_HEADER:-}" = "all" ]; }; then
        if [ "${FAIL_PARTIAL:-0}" = "1" ]; then
            builtin printf 'PARTIAL|'
        fi
        return 1
    fi
    builtin printf "$@"
}
'''
        manifest_rel = (Path("results") / "proteomics" / "manifests" /
                        "PXD000001.pride_download.tsv")

        for fail_header, partial in (
            ("1", "0"), ("2", "1"), ("3", "1"), ("all", "1"),
        ):
            with self.subTest(fail_header=fail_header), T.test_workdir() as tmp:
                self.install_stub(tmp)
                self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
                manifest = tmp / manifest_rel
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text("STALE\n", encoding="utf-8")
                result = T.run_rule(
                    tmp, shim + dl_cmd,
                    {"FAIL_HEADER": fail_header, "FAIL_PARTIAL": partial},
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(manifest.exists(), "header failure published a manifest")
                self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])
                self.assertEqual(
                    list((tmp / "results" / "proteomics").glob(".pride_*")), [])

        # Mutation: restoring the old unchecked header group publishes the
        # partial header with rc 0, so the production assertions above catch it.
        helper = (T.ROOT / "scripts" / "download_manifest.sh").read_text(encoding="utf-8")
        start = helper.index("    if ! {\n")
        end_marker = "\n    fi\n}\n"
        end = helper.index(end_marker, start) + len(end_marker)
        old_header_bug = r'''    if ! {
        printf '# fetchngs download manifest v1\n'
        if [ -n "$MANIFEST_SAMPLE" ]; then
            printf '# sample\t%s\n' "$MANIFEST_SAMPLE"
        fi
        printf 'path\tbytes\tintegrity\n'
    } > "$MANIFEST_TMP"; then
        rm -f "$MANIFEST_TMP"
        return 1
    fi
}
'''
        mutated_helper = helper[:start] + old_header_bug + helper[end:]
        self.assertNotEqual(mutated_helper, helper)
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            manifest = tmp / manifest_rel
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text("STALE\n", encoding="utf-8")
            mut_helper = tmp / "mutated_download_manifest.sh"
            mut_helper.write_text(mutated_helper, encoding="utf-8")
            mutated_cmd = dl_cmd.replace(
                "source scripts/download_manifest.sh",
                "source %s" % mut_helper,
                1,
            )
            self.assertNotEqual(mutated_cmd, dl_cmd)
            result = T.run_rule(
                tmp, shim + mutated_cmd,
                {"FAIL_HEADER": "2", "FAIL_PARTIAL": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = manifest.read_text().splitlines()
            self.assertEqual(lines[0], "# fetchngs download manifest v1")
            self.assertEqual(lines[1], "PARTIAL|path\tbytes\tintegrity")
            self.assertEqual(list(manifest.parent.glob("*.tmp.*")), [])

    def test_pride_timeout_wrapper_policy_and_mutation(self):
        cmds = T.debug_commands()
        meta_cmd = cmds["pride_files_metadata_pride_PXD000001"]
        dl_cmd = cmds["pride_download_pride_PXD000001"]
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            meta = tmp / "results" / "proteomics" / "metadata" / "PXD000001.files.json"
            meta.write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, meta_cmd, {"STUB_TIMEOUT_FAIL": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(meta.exists(), "timeout left stale metadata output")
            timeout_calls = T.read_calls(tmp, "timeout")
            self.assertEqual(len(timeout_calls), 1)
            self.assertIn("--signal=TERM", timeout_calls[0]["argv"])
            self.assertIn("--kill-after=30s", timeout_calls[0]["argv"])
            self.assertIn("3600s", timeout_calls[0]["argv"])

            self.assertEqual(T.run_rule(tmp, meta_cmd).returncode, 0)
            files_dir = tmp / "results" / "proteomics" / "files" / "PXD000001"
            (files_dir).mkdir(parents=True, exist_ok=True)
            (files_dir / "stale.raw").write_text("STALE", encoding="utf-8")
            result = T.run_rule(tmp, dl_cmd, {"STUB_TIMEOUT_FAIL": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(files_dir.exists(), "timeout left stale download dir")

        # Mutation: dropping the timeout wrapper makes a timed-out pridepy
        # call look successful (the stub returns normally without the wrapper).
        wrapper = "timeout --signal=TERM --kill-after=30s {config.pride_timeout_seconds}s \\\\\n"
        mutated = T.debug_commands_mutated([(wrapper, "")])
        with T.test_workdir() as tmp:
            self.install_stub(tmp)
            result = T.run_rule(
                tmp, mutated["pride_files_metadata_pride_PXD000001"],
                {"STUB_TIMEOUT_FAIL": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)


class SampleNamesRuleTest(unittest.TestCase):
    def test_sample_names_rule_writes_mapping_and_report(self):
        cmd = T.debug_commands(T.EDITS_NAMES)["sra_sample_names"]
        with T.test_workdir() as tmp:
            (tmp / ".fetchngs").mkdir(exist_ok=True)
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("SRR9984183\n")
            (tmp / "test" / "fixtures" / "sample_names.csv").write_text(
                "accession,name,sample\nSRR9984183,{run_accession}_{scientific_name},liver\n"
            )
            T.write_runinfo_owned(tmp, "SRR9984183", [runinfo_row()], RUNINFO_HEADER)
            result = T.run_rule(tmp, cmd)
            self.assertEqual(result.returncode, 0, result.stderr)
            mapping = tmp / "results" / "ngs" / "metadata" / "sample_names.tsv"
            report = tmp / "results" / "ngs" / "samplesheet" / "sample_names_report.tsv"
            self.assertTrue(mapping.is_file() and report.is_file())
            lines = mapping.read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(lines[0].split("\t")[:3], ["run_accession", "sample_name", "sample_label"])
            fields = lines[1].split("\t")
            self.assertEqual(fields[0], "SRR9984183")
            self.assertEqual(fields[1], "SRR9984183_Homo_sapiens")
            self.assertEqual(fields[2], "liver")
            report_lines = report.read_text().splitlines()
            self.assertGreaterEqual(len(report_lines), 2)
            self.assertIn("named", "\n".join(report_lines))

    def test_sample_names_invalid_file_and_fastqdl_rejected(self):
        cmd = T.debug_commands(T.EDITS_NAMES)["sra_sample_names"]
        with T.test_workdir() as tmp:
            (tmp / ".fetchngs").mkdir(exist_ok=True)
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("SRR9984183\n")
            T.write_runinfo_owned(tmp, "SRR9984183", [runinfo_row()], RUNINFO_HEADER)
            (tmp / "test" / "fixtures" / "sample_names.csv").write_text(
                "accession,name,sample\nBAD,{run_accession},x\n"
            )
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((tmp / "results" / "ngs" / "metadata" / "sample_names.tsv").exists())

        edits = T.EDITS_FASTQDL_NOARGS + T.EDITS_NAMES
        cmd = T.debug_commands(edits)["sra_sample_names"]
        with T.test_workdir() as tmp:
            (tmp / ".fetchngs").mkdir(exist_ok=True)
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("SRR9984183\n")
            T.write_runinfo_owned(tmp, "SRR9984183", [runinfo_row()], RUNINFO_HEADER)
            result = T.run_rule(tmp, cmd)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("fastq-dl", result.stderr + result.stdout)


class AggregatesTest(unittest.TestCase):
    def test_combine_samplesheets_mappings_multiqc_and_missing_file_error(self):
        cmds = T.debug_commands()
        with T.test_workdir() as tmp:
            (tmp / ".fetchngs").mkdir(exist_ok=True)
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("IDB\nIDA\nIDC\n")
            sheet_dir = tmp / "results" / "ngs" / "samplesheet"
            sheet_dir.mkdir(parents=True, exist_ok=True)
            header = "sample,fastq_1,fastq_2\n"
            (sheet_dir / "IDA.samplesheet.csv").write_text(header + '"S2","f2","g2"\n')
            (sheet_dir / "IDB.samplesheet.csv").write_text(header + '"S1","f1","g1"\n')
            (sheet_dir / "IDC.samplesheet.csv").write_text("")
            result = T.run_rule(tmp, cmds["combine_samplesheets"])
            self.assertEqual(result.returncode, 0, result.stderr)
            out = (sheet_dir / "samplesheet.csv").read_text().splitlines()
            self.assertEqual(out, ["sample,fastq_1,fastq_2", '"S1","f1","g1"', '"S2","f2","g2"'])

            mh = "run_accession,sample_name\n"
            (sheet_dir / "IDA.mappings.csv").write_text(mh + "R2,S2\n")
            (sheet_dir / "IDB.mappings.csv").write_text(mh + "R1,S1\n")
            (sheet_dir / "IDC.mappings.csv").write_text("")
            result = T.run_rule(tmp, cmds["combine_mappings"])
            self.assertEqual(result.returncode, 0, result.stderr)
            mout = (sheet_dir / "id_mappings.csv").read_text().splitlines()
            self.assertEqual(mout, ["run_accession,sample_name", "R1,S1", "R2,S2"])
            result = T.run_rule(tmp, cmds["multiqc_mappings_config"])
            self.assertEqual(result.returncode, 0, result.stderr)
            conf = (sheet_dir / "multiqc_config.yml").read_text()
            self.assertIn("sample_names_rename_buttons:\n  - run_accession\n  - sample_name", conf)
            self.assertIn("- [R1, S1]", conf)

        with T.test_workdir() as tmp:
            (tmp / ".fetchngs").mkdir(exist_ok=True)
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("MISSING\n")
            result = T.run_rule(tmp, cmds["combine_samplesheets"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected per-id samplesheet", result.stderr)
            result = T.run_rule(tmp, cmds["combine_mappings"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected per-id mappings", result.stderr)


class GateMatrixTest(unittest.TestCase):
    def assert_branch(self, args, present=(), absent=()):
        proc, text = dry_run(*args)
        self.assertEqual(proc.returncode, 0, text[-800:])
        rules = plan_rules(text)
        for name in present:
            self.assertIn(name, rules, "%s missing for %s" % (name, args))
        for name in absent:
            self.assertNotIn(name, rules, "%s unexpectedly planned for %s" % (name, args))
        env_lines = [l for l in text.splitlines() if l.strip().startswith("env=")]
        self.assertTrue(env_lines)
        self.assertTrue(all(l.strip() == "env=conda" for l in env_lines), set(l.strip() for l in env_lines))
        self.assertNotIn("env=singularity", text)
        self.assertNotIn("env=docker", text)
        return rules, text

    def test_download_branch_gates(self):
        rules, text = self.assert_branch(
            [],
            present=["sra_fastq_ftp_sra_SRR9984183", "sra_prefetch_fallback_sra_SRR9984183",
                     "sra_fastq_sratools_fallback_sra_SRR9984183",
                     "pride_files_metadata_pride_PXD000001", "pride_download_pride_PXD000001"],
            absent=["sra_prefetch_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183",
                    "sra_fastq_aspera_sra_SRR9984183", "sra_fastq_fastqdl_sra_SRR9984183"],
        )
        self.assertIn("Plan: would run: 28", text)
        self.assert_branch(
            ["--download_method", "sratools"],
            present=["sra_prefetch_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183"],
            absent=["sra_fastq_ftp_sra_SRR9984183", "sra_prefetch_fallback_sra_SRR9984183"],
        )
        self.assert_branch(
            ["--download_method", "sratools", "--dbgap_key", "dummy.ngc"],
            present=["sra_prefetch_dbgap_sra_SRR9984183", "sra_fastq_sratools_dbgap_sra_SRR9984183"],
            absent=["sra_prefetch_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183"],
        )
        self.assert_branch(
            ["--download_method", "aspera"],
            present=["sra_fastq_aspera_sra_SRR9984183",
                     "sra_fastq_ftp_aspera_fallback_sra_SRR9984183",
                     "sra_prefetch_fallback_sra_SRR9984183"],
            absent=["sra_fastq_ftp_sra_SRR9984183", "sra_fastq_fastqdl_sra_SRR9984183"],
        )
        self.assert_branch(
            ["--download_method", "fastq-dl", "extra_fastqdl_args=--protocol https"],
            present=["sra_fastq_fastqdl_sra_SRR9984183", "sra_prefetch_fallback_sra_SRR9984183"],
            absent=["sra_fastq_ftp_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183"],
        )
        self.assert_branch(
            ["--sra_tools_fallback", "false"],
            present=["sra_fastq_ftp_sra_SRR9984183"],
            absent=["sra_prefetch_fallback_sra_SRR9984183", "sra_fastq_sratools_fallback_sra_SRR9984183"],
        )
        self.assert_branch(
            ["--skip_download", "true"],
            present=["sra_to_samplesheet_sra_SRR9984183", "pride_files_metadata_pride_PXD000001"],
            absent=["sra_fastq_ftp_sra_SRR9984183", "sra_prefetch_fallback_sra_SRR9984183",
                    "pride_download_pride_PXD000001"],
        )

    def test_pride_only_sample_names_pipelines_and_invalid_options(self):
        rules, _ = self.assert_branch(
            ["--samples", "PXD000001"],
            present=["check_ids", "pride_files_metadata_pride_PXD000001",
                     "pride_download_pride_PXD000001"],
            absent=["sra_fastq_ftp_sra_SRR9984183", "sra_ids_to_runinfo_sra_SRR9984183"],
        )
        self.assertEqual(rules, {"check_ids", "pride_files_metadata_pride_PXD000001",
                                 "pride_download_pride_PXD000001", "combine_samplesheets",
                                 "combine_mappings", "multiqc_mappings_config"})
        rules, _ = self.assert_branch(
            ["--sample_names", "test/fixtures/sample_names.csv"],
            present=["sra_sample_names", "sra_fastq_ftp_sra_SRR9984183"],
        )
        self.assertIn("sra_sample_names", rules)
        for pipeline in ("ampliseq", "atacseq", "detaxizer", "mag", "metatdenovo",
                         "rnaseq", "sarek", "taxprofiler", "viralmetagenome", "viralrecon"):
            self.assert_branch(
                ["--nf_core_pipeline", pipeline],
                present=["sra_to_samplesheet_sra_SRR9984183"],
            )
        for bad_args, needle in (
            (["--download_method", "aws"], "invalid value 'aws'"),
            (["--nf_core_pipeline", "not_a_pipeline"], "invalid value"),
            (["--proteomics_file_categories", "NOPE"], "invalid value 'NOPE'"),
        ):
            proc, text = dry_run(*bad_args)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(needle, text)


def dry_run_workflow_text(text, *args):
    """Run dry-run on a mutated workflow copy (mutation self-tests)."""
    tmp = Path(tempfile.mkdtemp(prefix="fetchngs-mut-"))
    try:
        (tmp / "main.oxoflow").write_text(text, encoding="utf-8")
        for entry in ("scripts", "test", "envs"):
            os.symlink(T.ROOT / entry, tmp / entry)
        proc = subprocess.run(
            [T.require_oxo(), "dry-run", "main.oxoflow", *args],
            cwd=tmp, capture_output=True, text=True, timeout=120,
        )
        return proc, proc.stdout + proc.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class DownloadMethodBoundaryTest(unittest.TestCase):
    # nf-core/fetchngs 2.0.0 at a41a9e370a3731188c713ac1a374ea10084f2491:
    # nextflow_schema.json `download_method.enum`
    UPSTREAM_VALUES = ("aspera", "aws", "fastq-dl", "ftp", "sratools")
    SUPPORTED = ("ftp", "sratools", "aspera", "fastq-dl")
    EXCLUDED = ("aws",)
    CHOICES_LINE = (
        'download_method = { default = "ftp", '
        'choices = ["ftp", "sratools", "aspera", "fastq-dl"] }'
    )

    def fail_message(self, value):
        return (
            "Error: invalid value '%s' for config 'download_method'. "
            "Allowed: [ftp, sratools, aspera, fastq-dl]" % value
        )

    def test_config_choices_cover_upstream_enum_and_no_aws_rule(self):
        match = re.search(
            r'^download_method\s*=\s*\{\s*default\s*=\s*"([^"]+)",'
            r'\s*choices\s*=\s*\[([^\]]*)\]\s*\}',
            T.MAIN_TEXT, re.MULTILINE,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "ftp")
        choices = re.findall(r'"([^"]+)"', match.group(2))
        self.assertEqual(choices, list(self.SUPPORTED))
        self.assertEqual(set(choices) | set(self.EXCLUDED), set(self.UPSTREAM_VALUES))
        self.assertEqual(set(choices) & set(self.EXCLUDED), set())
        # Every download_method gate uses a ported value; no rule silently
        # carries an unreachable aws branch.
        gates = set(re.findall(r'config\.download_method == "([^"]+)"', T.MAIN_TEXT))
        self.assertTrue(gates)
        self.assertLessEqual(gates, set(self.SUPPORTED))
        self.assertNotIn('download_method == "aws"', T.MAIN_TEXT)
        self.assertNotIn("download_method == 'aws'", T.MAIN_TEXT)
        # Same-class sweep: the other upstream 2.0.0 enum parameter,
        # nf_core_pipeline, is fully supported (10 values + empty default);
        # the generic/deprecated upstream enums are deliberately not declared.
        nf_match = re.search(
            r'^nf_core_pipeline\s*=\s*\{\s*default\s*=\s*"",'
            r'\s*choices\s*=\s*\[([^\]]*)\]',
            T.MAIN_TEXT, re.MULTILINE,
        )
        self.assertIsNotNone(nf_match)
        self.assertEqual(
            re.findall(r'"([^"]*)"', nf_match.group(1)),
            ["", "ampliseq", "atacseq", "detaxizer", "mag", "metatdenovo",
             "rnaseq", "sarek", "taxprofiler", "viralmetagenome", "viralrecon"],
        )
        self.assertNotRegex(
            T.MAIN_TEXT,
            r"(?m)^(?:force_sratools_download|skip_fastq_download|publish_dir_mode)\s*=",
        )

    def test_all_five_upstream_values_and_invalid_value_executed(self):
        default_proc, default_text = dry_run()
        self.assertEqual(default_proc.returncode, 0, default_text[-800:])
        default_rules = plan_rules(default_text)
        self.assertEqual(len(default_rules), 28)
        self.assertIn("sra_fastq_ftp_sra_SRR9984183", default_rules)
        # Explicit default ftp plans the identical rule set.
        ftp_proc, ftp_text = dry_run("--download_method", "ftp")
        self.assertEqual(ftp_proc.returncode, 0, ftp_text[-800:])
        self.assertEqual(plan_rules(ftp_text), default_rules)

        for method, present, absent in (
            ("sratools",
             ["sra_prefetch_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183"],
             ["sra_fastq_ftp_sra_SRR9984183", "sra_fastq_aspera_sra_SRR9984183",
              "sra_fastq_fastqdl_sra_SRR9984183", "sra_prefetch_fallback_sra_SRR9984183"]),
            ("aspera",
             ["sra_fastq_aspera_sra_SRR9984183",
              "sra_fastq_ftp_aspera_fallback_sra_SRR9984183",
              "sra_prefetch_fallback_sra_SRR9984183"],
             ["sra_fastq_ftp_sra_SRR9984183", "sra_fastq_fastqdl_sra_SRR9984183"]),
            ("fastq-dl",
             ["sra_fastq_fastqdl_sra_SRR9984183",
              "sra_prefetch_fallback_sra_SRR9984183",
              "sra_fastq_sratools_fallback_sra_SRR9984183"],
             ["sra_fastq_ftp_sra_SRR9984183", "sra_fastq_sratools_sra_SRR9984183",
              "sra_fastq_aspera_sra_SRR9984183"]),
        ):
            with self.subTest(method=method):
                proc, text = dry_run("--download_method", method)
                self.assertEqual(proc.returncode, 0, text[-800:])
                rules = plan_rules(text)
                for name in present:
                    self.assertIn(name, rules)
                for name in absent:
                    self.assertNotIn(name, rules)

        for value in ("aws", "bogus"):
            with self.subTest(invalid=value):
                proc, text = dry_run("--download_method", value)
                self.assertNotEqual(proc.returncode, 0, text[-800:])
                self.assertIn(self.fail_message(value), text)
                self.assertNotIn("Plan:", text)
                self.assertNotIn("would run", text)
        # --download_method=<value> takes the same fail-fast path.
        proc, text = dry_run("--download_method=aws")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(self.fail_message("aws"), text)
        self.assertNotIn("Plan:", text)

    def test_validation_weakening_mutation_plans_silently(self):
        # Mutation self-test: weakening the config choices lets aws pass the
        # boundary and plan a run with zero download rules (the samplesheet
        # script guard catches it only once that rule runs); the fail-closed
        # assertions above catch the regression before any rule is planned.
        self.assertIn(self.CHOICES_LINE, T.MAIN_TEXT)
        download_rules = (
            "sra_fastq_ftp_sra_SRR9984183",
            "sra_prefetch_sra_SRR9984183",
            "sra_fastq_sratools_sra_SRR9984183",
            "sra_fastq_fastqdl_sra_SRR9984183",
            "sra_prefetch_fallback_sra_SRR9984183",
            "sra_fastq_sratools_fallback_sra_SRR9984183",
            "sra_fastq_aspera_sra_SRR9984183",
            "sra_fastq_ftp_aspera_fallback_sra_SRR9984183",
        )
        mutations = {
            "choices-removed": T.MAIN_TEXT.replace(
                self.CHOICES_LINE, 'download_method = { default = "ftp" }', 1),
            "aws-allowed": T.MAIN_TEXT.replace(
                self.CHOICES_LINE,
                'download_method = { default = "ftp", '
                'choices = ["ftp", "sratools", "aspera", "fastq-dl", "aws"] }',
                1,
            ),
        }
        for label, mutated in mutations.items():
            with self.subTest(mutation=label):
                self.assertNotEqual(mutated, T.MAIN_TEXT)
                for value in ("aws", "bogus"):
                    proc, text = dry_run_workflow_text(
                        mutated, "--download_method", value)
                    if label == "aws-allowed" and value == "bogus":
                        self.assertNotEqual(proc.returncode, 0)
                        self.assertIn("invalid value 'bogus'", text)
                        continue
                    self.assertEqual(proc.returncode, 0, text[-800:])
                    self.assertIn("Plan: would run:", text)
                    rules = plan_rules(text)
                    self.assertEqual(len(rules), 19)
                    self.assertIn("sra_to_samplesheet_sra_SRR9984183", rules)
                    for name in download_rules:
                        self.assertNotIn(name, rules)


class RuleShellIntegrationTest(unittest.TestCase):
    def test_check_ids_and_python_rule_chain_end_to_end(self):
        cmds = T.debug_commands()
        with T.test_workdir() as tmp:
            result = T.run_rule(tmp, cmds["check_ids"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (tmp / "results" / "pipeline_info" / "input_ids.txt").read_text().splitlines(),
                ["DRR028935", "ERR1160846", "PXD000001", "SRR9984183"],
            )
            self.assertEqual(
                (tmp / ".fetchngs" / "sra_ids.txt").read_text().splitlines(),
                ["DRR028935", "ERR1160846", "SRR9984183"],
            )
            self.assertEqual(
                (tmp / ".fetchngs" / "pride_ids.txt").read_text().splitlines(),
                ["PXD000001"],
            )

        raw_header = [
            "run_accession", "experiment_accession", "sample_accession",
            "experiment_alias", "run_alias", "sample_alias", "experiment_title",
            "sample_title", "sample_description", "library_layout",
            "library_strategy", "instrument_platform", "scientific_name",
            "fastq_ftp", "fastq_md5", "fastq_aspera",
        ]
        raw = {
            "run_accession": "SRR9984183", "experiment_accession": "SRX1",
            "sample_accession": "SAMN1", "experiment_alias": "SRX1_alias",
            "run_alias": "SRR9984183_alias", "sample_alias": "SAMN1_alias",
            "experiment_title": "exp", "sample_title": "sample",
            "sample_description": "desc", "library_layout": "PAIRED",
            "library_strategy": "RNA-Seq", "instrument_platform": "ILLUMINA",
            "scientific_name": "Homo sapiens",
            "fastq_ftp": "ftp.example/SRR9984183_1.fastq.gz;ftp.example/SRR9984183_2.fastq.gz",
            "fastq_md5": "a" * 32 + ";" + "b" * 32,
            "fastq_aspera": "fasp.example:/v/SRR9984183_1.fastq.gz;fasp.example:/v/SRR9984183_2.fastq.gz",
        }
        with T.test_workdir() as tmp:
            (tmp / ".fetchngs" / "sra_ids.txt").write_text("SRR9984183\n")
            T.write_tsv(tmp / "results" / "ngs" / "metadata" / "SRR9984183.runinfo.tsv",
                        [raw], raw_header)
            result = T.run_rule(tmp, cmds["sra_runinfo_to_ftp_sra_SRR9984183"])
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, cmds["sra_run_ownership"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                (tmp / ".fetchngs" / "run_owner.tsv").read_text().splitlines(),
                ["run_accession\towner_sample", "SRR9984183\tSRR9984183"],
            )
            result = T.run_rule(tmp, cmds["sra_apply_ownership_sra_SRR9984183"])
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, cmds["sra_to_samplesheet_sra_SRR9984183"])
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, cmds["combine_samplesheets"])
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, cmds["combine_mappings"])
            self.assertEqual(result.returncode, 0, result.stderr)
            result = T.run_rule(tmp, cmds["multiqc_mappings_config"])
            self.assertEqual(result.returncode, 0, result.stderr)
            sheet = tmp / "results" / "ngs" / "samplesheet" / "samplesheet.csv"
            lines = sheet.read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0].startswith('"sample"'))
            self.assertIn("SRR9984183_1.fastq.gz", lines[1])
            mappings = (tmp / "results" / "ngs" / "samplesheet" / "id_mappings.csv").read_text()
            self.assertIn("SRR9984183", mappings)
            conf = (tmp / "results" / "ngs" / "samplesheet" / "multiqc_config.yml").read_text()
            self.assertIn("sample_names_rename_buttons:", conf)


class EnvAuditMutationTest(unittest.TestCase):
    def copy_repo(self):
        tmp = Path(tempfile.mkdtemp(prefix="fetchngs-mut-"))
        ignore = shutil.ignore_patterns(".git", "results*", ".oxo-flow", "__pycache__", "*.pyc")
        dst = tmp / "repo"
        shutil.copytree(T.ROOT, dst, ignore=ignore)
        return tmp, dst

    def test_mutations_are_caught_by_env_audit(self):
        # Baseline audit passes on the untouched copy.
        tmp, dst = self.copy_repo()
        try:
            proc = subprocess.run([sys.executable, "test/env_pin_audit.py"],
                                  cwd=dst, capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            # Mutation 1: a container directive injected into the workflow.
            main_path = dst / "main.oxoflow"
            original = main_path.read_text()
            main_path.write_text(original.replace(
                'conda = "envs/python313.yaml"',
                'singularity = "docker://quay.io/biocontainers/python:3.13.7"',
                1,
            ))
            proc = subprocess.run([sys.executable, "test/env_pin_audit.py"],
                                  cwd=dst, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("container directive", proc.stdout)
            main_path.write_text(original)

            # Mutation 2: an unpinned dependency in an env spec.
            spec_path = dst / "envs" / "python313.yaml"
            original = spec_path.read_text()
            spec_path.write_text(original.replace("- python=3.13.7", "- python>=3.13", 1))
            proc = subprocess.run([sys.executable, "test/env_pin_audit.py"],
                                  cwd=dst, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("not exact-pinned", proc.stdout)
            spec_path.write_text(original)

            # Mutation 3: drop a helper-required tool package (grep).
            gw_path = dst / "envs" / "gzip-wget.yaml"
            gw_original = gw_path.read_text()
            gw_path.write_text(gw_original.replace("  - grep=3.12\n", ""))
            proc = subprocess.run([sys.executable, "test/env_pin_audit.py"],
                                  cwd=dst, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("lacks required tool packages", proc.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
