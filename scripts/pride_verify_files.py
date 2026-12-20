#!/usr/bin/env python3
"""Validate PRIDE metadata JSON and staged PRIDE downloads.

PRIDE metadata JSON is written by `pridepy stream-files-metadata`; the
download rule stages every selected file in a fresh directory before
publishing it.  These checks make stale/failed PRIDE runs fail closed:

* metadata mode (`--metadata <json>`): require a valid JSON list of file
  records with non-empty, flat `fileName` values (PRIDE's archive layout is
  flat; rejecting path separators also prevents accidental traversal).
* download mode (`<json> <file-list> <stage-dir>`): every selected file must
  exist and be non-empty; optional `fileSizeBytes` must match exactly, with
  the PRIDE metadata convention that gzip-compressed files report their
  uncompressed byte size (verified by streaming gzip to EOF; corrupt gzip
  archives fail closed); an optional `checksum` value is verified when it is
  a recognised MD5/SHA-1/SHA-256/SHA-512 hex digest (PRIDE's per-record
  checksum field is often empty and legacy records can carry SHA-1, so an
  unrecognised non-empty value is reported as a warning rather than treated
  as a false mismatch).
"""

import gzip
import hashlib
import json
import os
import re
import sys
import zlib

DIGEST_LENGTHS = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}
PREFIX_RE = re.compile(r"^(md5|sha1|sha256|sha512)\s*[:=]\s*(.+)$", re.IGNORECASE)
HEX_RE = re.compile(r"^[0-9a-f]+$")


def fail(message):
    sys.exit("ERROR: {}".format(message))


def load_metadata(path):
    try:
        with open(path, "r", encoding="utf-8") as fin:
            records = json.load(fin)
    except (OSError, ValueError) as error:
        fail("cannot read PRIDE file metadata {}: {}".format(path, error))
    if not isinstance(records, list):
        fail("PRIDE file metadata {} is not a JSON list".format(path))
    for record in records:
        if not isinstance(record, dict):
            fail("PRIDE file metadata {} contains a non-object record".format(path))
        name = record.get("fileName")
        if not isinstance(name, str) or not name:
            fail("PRIDE file metadata {} contains a record without fileName".format(path))
        if "/" in name or "\\" in name or name in (".", ".."):
            fail("PRIDE file metadata {} has an unsafe fileName {!r}".format(path, name))
    return records


def parse_checksum(value):
    """Return (algorithm, lowercase hex) for a recognised digest, else None."""
    raw = str(value).strip()
    if not raw:
        return None
    match = PREFIX_RE.match(raw)
    if match:
        algorithm = match.group(1).lower()
        hex_value = match.group(2).strip().lower()
        if len(hex_value) != {
            "md5": 32, "sha1": 40, "sha256": 64, "sha512": 128
        }[algorithm]:
            return None
    else:
        hex_value = raw.lower()
        algorithm = DIGEST_LENGTHS.get(len(hex_value))
        if algorithm is None:
            return None
    if not HEX_RE.match(hex_value):
        return None
    if algorithm not in hashlib.algorithms_available:
        return None
    return algorithm, hex_value


def compute_digest(path, algorithm):
    digest = hashlib.new(algorithm)
    with open(path, "rb") as fin:
        for chunk in iter(lambda: fin.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_gzip(path):
    with open(path, "rb") as fin:
        return fin.read(2) == b"\x1f\x8b"


def gzip_uncompressed_size(name, path, limit=None):
    total = 0
    try:
        with gzip.open(path, "rb") as fin:
            for chunk in iter(lambda: fin.read(1024 * 1024), b""):
                total += len(chunk)
                if limit is not None and total > limit:
                    fail(
                        "PRIDE file size mismatch for {}: compressed {} bytes, "
                        "decompressed size exceeds metadata fileSizeBytes "
                        "{}".format(name, os.path.getsize(path), limit)
                    )
    except (OSError, EOFError, zlib.error) as error:
        fail("cannot decompress gzip PRIDE file {}: {}".format(name, error))
    return total


def validate_metadata(json_path):
    records = load_metadata(json_path)
    print("Validated PRIDE metadata: {} file record(s)".format(len(records)))


def verify_downloads(json_path, list_path, directory):
    records = load_metadata(json_path)
    by_name = {record["fileName"]: record for record in records}
    names = []
    try:
        with open(list_path, "r", encoding="utf-8") as fin:
            for line in fin:
                name = line.strip()
                if name:
                    names.append(name)
    except OSError as error:
        fail("cannot read selected PRIDE file list {}: {}".format(list_path, error))
    if not names:
        fail("no PRIDE files selected")
    for name in names:
        if "/" in name or "\\" in name or name in (".", ".."):
            fail("unsafe selected PRIDE fileName {!r}".format(name))
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            fail("downloaded PRIDE file is missing: {}".format(name))
        actual_size = os.path.getsize(path)
        if actual_size == 0:
            fail("downloaded PRIDE file is empty: {}".format(name))
        record = by_name.get(name)
        if record is None:
            fail("downloaded PRIDE file has no metadata record: {}".format(name))
        expected_size = record.get("fileSizeBytes")
        if expected_size not in (None, ""):
            try:
                expected_size = int(expected_size)
            except (TypeError, ValueError):
                fail("invalid fileSizeBytes for {}: {!r}".format(name, expected_size))
            if is_gzip(path):
                # PRIDE's REST metadata reports the uncompressed byte
                # count for gzip files (e.g. PXD000001's mztab.gz:
                # metadata 497985, compressed 103845, decompressed
                # 497985). Validate the gzip stream whenever a metadata
                # size is present, accepting either the compressed on-disk
                # size or the decompressed byte count; corrupt archives fail
                # closed even when the compressed size happens to match.
                uncompressed_size = gzip_uncompressed_size(
                    name, path,
                    limit=expected_size if actual_size != expected_size
                    else None
                )
                if (actual_size != expected_size
                        and uncompressed_size != expected_size):
                    fail(
                        "PRIDE file size mismatch for {}: expected {} "
                        "(uncompressed metadata size), got {} compressed / "
                        "{} decompressed".format(
                            name, expected_size, actual_size, uncompressed_size
                        )
                    )
            elif actual_size != expected_size:
                fail(
                    "PRIDE file size mismatch for {}: expected {}, got "
                    "{}".format(name, expected_size, actual_size)
                )
        checksum = record.get("checksum")
        if checksum not in (None, ""):
            parsed = parse_checksum(checksum)
            if parsed is None:
                print(
                    "WARNING: unsupported checksum format for {}: {!r}".format(
                        name, checksum
                    ),
                    file=sys.stderr,
                )
                continue
            algorithm, expected_digest = parsed
            actual_digest = compute_digest(path, algorithm)
            if actual_digest != expected_digest:
                fail(
                    "PRIDE {} checksum mismatch for {}: expected {}, got {}".format(
                        algorithm, name, expected_digest, actual_digest
                    )
                )
    print("Verified {} PRIDE file(s)".format(len(names)))


def main():
    argv = sys.argv[1:]
    if len(argv) == 2 and argv[0] == "--metadata":
        validate_metadata(argv[1])
        return 0
    if len(argv) == 3:
        verify_downloads(argv[0], argv[1], argv[2])
        return 0
    sys.exit(
        "usage: pride_verify_files.py --metadata <files.json>\n"
        "       pride_verify_files.py <files.json> <selected_files.txt> <stage_dir>"
    )


if __name__ == "__main__":
    sys.exit(main())
