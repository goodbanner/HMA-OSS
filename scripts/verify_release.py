#!/usr/bin/env python3
"""Verify the release manager, its module copy, and the generated trust certificate.

Only public build artifacts are read. No keystore or credentials are required.
The release variant is checked from filenames and AGP metadata when available;
this does not execute the module or establish Android runtime compatibility.
"""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import zipfile


MAX_INPUT_BYTES = 256 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_ZIP_ENTRIES = 20_000
MAX_ZIP_DEPTH = 4


class VerificationError(ValueError):
    """A required artifact or consistency check failed."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_artifact(path):
    if not path.is_file():
        raise VerificationError(f"Artifact is not a regular file: {path}")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise VerificationError(f"Artifact exceeds {MAX_INPUT_BYTES} bytes: {path}")
    data = path.read_bytes()
    if not data or len(data) > MAX_INPUT_BYTES:
        raise VerificationError(f"Artifact is empty or too large: {path}")
    return data


def magic_certificate(source):
    """Decode GenerateSignInfoTask's Java signed decimal byte array."""
    source = re.sub(r"/\*.*?\*/|//[^\n]*", "", source, flags=re.DOTALL)
    arrays = re.findall(r"\bbyte\s*\[\s*\]\s+magicNumbers\s*=\s*\{([^{}]*)\}\s*;", source)
    if len(arrays) != 1:
        raise VerificationError("Magic must contain exactly one literal magicNumbers byte array")
    tokens = arrays[0].split(",")
    if tokens and not tokens[-1].strip():
        tokens.pop()
    if not tokens:
        raise VerificationError("Magic certificate array is empty")
    values = []
    for token in tokens:
        token = token.strip()
        if not re.fullmatch(r"-?\d+", token):
            raise VerificationError("Magic contains a non-decimal byte value")
        value = int(token)
        if not -128 <= value <= 127:
            raise VerificationError("Magic byte value is outside the signed Java byte range")
        values.append(value & 0xFF)
    return bytes(values)


def parse_apksigner(stdout):
    schemes = dict(re.findall(
        r"^Verified using v(\d+(?:\.\d+)*) scheme[^\r\n]*: (true|false)\s*$",
        stdout, flags=re.MULTILINE,
    ))
    if not any(int(version.split(".")[0]) >= 2 and result == "true"
               for version, result in schemes.items()):
        raise VerificationError("apksigner did not verify an APK signature scheme v2 or newer")
    # Build Tools 37 labels ordinary signers by scheme instead of "Signer #1".
    # Inspect every certificate line so an unknown/rotated signer cannot hide
    # beside a recognized one. Source stamps are independent of APK signers.
    certificates = re.findall(
        r"^(.+) certificate SHA-256 digest: ([^\r\n]*)\r?$",
        stdout, flags=re.MULTILINE,
    )
    signers = [(label, digest.strip()) for label, digest in certificates
               if label not in ("Source Stamp Signer", "Source Stamp Signer:")]
    counts = re.findall(r"^Number of signers: ([^\r\n]*)\r?$", stdout, flags=re.MULTILINE)
    if len(signers) != 1 or counts != ["1"]:
        raise VerificationError("Expected exactly one manager APK signer")
    label, digest = signers[0]
    if not re.fullmatch(
            r"Signer #1:?|V2 Signer:|V3\.0 Signer:"
            r"(?: \(minSdkVersion=\d+, maxSdkVersion=\d+\))?", label):
        raise VerificationError(f"Unsupported APK signer label: {label}")
    if any(schemes.get(version) == "true" for version in ("3.1", "3.2")):
        raise VerificationError("Rotated or hybrid APK signers are not supported")
    if label.startswith("V2 ") and schemes.get("2") != "true":
        raise VerificationError("V2 signer label requires a verified v2 signature")
    if label.startswith("V3.0 ") and schemes.get("3") != "true":
        raise VerificationError("V3.0 signer label requires a verified v3 signature")
    digest = digest.replace(":", "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise VerificationError("apksigner returned an invalid certificate SHA-256 digest")
    return digest, {version: result == "true" for version, result in schemes.items()}


def verify_apk_signature(apksigner, apk):
    command = [str(apksigner), "verify", "--verbose", "--print-certs", str(apk)]
    result = subprocess.run(command, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120, check=False)
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise VerificationError(f"apksigner verification failed ({result.returncode}): {details}")
    try:
        digest, schemes = parse_apksigner(result.stdout)
    except VerificationError as exc:
        raise VerificationError(
            f"{exc}\napksigner: {apksigner}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        ) from exc
    return {"command": command, "certificate_sha256": digest, "schemes": schemes,
            "stdout": result.stdout, "stderr": result.stderr}


def inspect_module(module_bytes):
    """Find one manager.apk, accepting the known root path and nested ZIP/APK paths."""
    managers = []
    properties = {}
    budget = {"entries": 0, "bytes": 0}

    def scan(data, prefix, depth):
        if depth > MAX_ZIP_DEPTH:
            raise VerificationError("Module archive nesting exceeds the verification limit")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                names = [info.filename for info in infos]
                if len(names) != len(set(names)):
                    raise VerificationError(f"Duplicate ZIP entry in {prefix or 'module'}")
                budget["entries"] += len(infos)
                budget["bytes"] += sum(info.file_size for info in infos)
                if budget["entries"] > MAX_ZIP_ENTRIES or budget["bytes"] > MAX_UNCOMPRESSED_BYTES:
                    raise VerificationError("Module exceeds ZIP verification resource limits")
                for info in infos:
                    name = info.filename
                    if (name.startswith("/") or "\\" in name or
                            any(part in (".", "..", "") for part in name.rstrip("/").split("/"))):
                        raise VerificationError(f"Non-canonical ZIP entry: {prefix}{name}")
                    if info.flag_bits & 1:
                        raise VerificationError(f"Encrypted ZIP entry: {prefix}{name}")
                    if info.file_size > MAX_INPUT_BYTES:
                        raise VerificationError(f"ZIP entry is too large: {prefix}{name}")
                damaged = archive.testzip()
                if damaged is not None:
                    raise VerificationError(f"ZIP CRC verification failed: {prefix}{damaged}")
                if depth == 0 and "module.prop" in names:
                    text = archive.read("module.prop").decode("utf-8")
                    for line in text.splitlines():
                        if not line.strip() or line.lstrip().startswith("#"):
                            continue
                        key, separator, value = line.partition("=")
                        if not separator or key in properties:
                            raise VerificationError("Invalid or duplicate module.prop property")
                        properties[key] = value
                for info in infos:
                    if info.is_dir():
                        continue
                    name = info.filename
                    if PurePosixPath(name).name == "manager.apk":
                        managers.append((prefix + name, archive.read(info)))
                    elif PurePosixPath(name).suffix.lower() in (".apk", ".zip"):
                        scan(archive.read(info), prefix + name + "!/", depth + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, UnicodeError) as exc:
            raise VerificationError(f"Invalid module archive at {prefix or 'root'}: {exc}") from exc

    scan(module_bytes, "", 0)
    if len(managers) != 1:
        raise VerificationError(f"Expected one embedded manager.apk; found {len(managers)}")
    if properties.get("id") != "hma_oss_zygisk":
        raise VerificationError("Module module.prop has an unexpected or missing id")
    return managers[0][0], managers[0][1], properties


def release_metadata(apk, module):
    if not apk.name.endswith("-release.apk") or not module.name.endswith("-release.zip"):
        raise VerificationError("Only original *-release.apk and *-release.zip artifacts are accepted")
    metadata_path = apk.parent / "output-metadata.json"
    if not metadata_path.exists():
        return {"evidence": "release filenames; AGP metadata unavailable", "agp_metadata": None}
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata["variantName"] != "release":
            raise VerificationError("AGP APK metadata variantName is not release")
        elements = [item for item in metadata["elements"] if item["outputFile"] == apk.name]
        if len(elements) != 1:
            raise VerificationError("AGP APK metadata does not identify exactly one matching APK")
        element = elements[0]
        return {"evidence": "release filenames and AGP variantName", "agp_metadata": str(metadata_path),
                "agp_metadata_sha256": sha256(metadata_path.read_bytes()),
                "application_id": metadata.get("applicationId"),
                "version_name": element.get("versionName"), "version_code": element.get("versionCode")}
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise VerificationError(f"Invalid AGP APK metadata: {exc}") from exc


def verify_release(args):
    release = release_metadata(args.apk, args.module)
    paths = {"apk": args.apk, "module": args.module, "magic": args.magic,
             "certificate": args.certificate}
    data = {name: read_artifact(path) for name, path in paths.items()}
    certificate = data["certificate"]
    if certificate.startswith(b"-----BEGIN") or certificate[0] != 0x30:
        raise VerificationError("--certificate must contain a public DER certificate, not PEM")
    magic = magic_certificate(data["magic"].decode("utf-8"))
    if magic != certificate:
        raise VerificationError("Magic certificate bytes differ from the public DER certificate")
    signature = verify_apk_signature(args.apksigner, args.apk)
    if signature["certificate_sha256"] != sha256(certificate):
        raise VerificationError("Manager APK signer differs from the public DER certificate and Magic")
    manager_path, manager, properties = inspect_module(data["module"])
    if manager != data["apk"]:
        raise VerificationError("Embedded manager.apk bytes differ from the release manager APK")
    for metadata_key, module_key in (("version_name", "version"), ("version_code", "versionCode")):
        value = release.get(metadata_key)
        if value is not None and str(value) != properties.get(module_key):
            raise VerificationError(f"Manager and module {module_key} differ")
    return {
        "schema_version": 1, "verified": True, "variant": "release", "git_commit": args.commit,
        "release": release,
        "artifacts": {name: {"path": str(paths[name]), "size": len(content), "sha256": sha256(content)}
                      for name, content in data.items()},
        "apksigner": signature,
        "certificate_sha256": sha256(certificate), "magic_certificate_sha256": sha256(magic),
        "embedded_manager": {"zip_path": manager_path, "size": len(manager),
                             "sha256": sha256(manager), "matches_apk": True},
        "module_properties": properties,
        "checks": {"apk_signature_v2_or_newer": True, "single_apk_signer": True,
                   "certificate_matches_signer": True, "magic_matches_certificate": True,
                   "embedded_manager_matches_apk": True, "module_zip_crc": True},
        "limitations": ["Release identity uses filenames and AGP metadata when supplied alongside the APK.",
                        "Magic is checked in the generated Java source, not decompiled release DEX.",
                        "No device installation or runtime compatibility check was performed."],
    }


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("apk", "module", "magic", "certificate", "apksigner", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--checksums", type=Path, help="Write sha256sum-compatible checksums including the report")
    parser.add_argument("--commit", help="Source Git commit recorded by the build workflow")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    inputs = {path.resolve() for path in (args.apk, args.module, args.magic, args.certificate,
                                         args.apksigner, args.apk.parent / "output-metadata.json")}
    outputs = [args.output] + ([args.checksums] if args.checksums else [])
    resolved_outputs = [path.resolve() for path in outputs]
    if any(path in inputs for path in resolved_outputs) or len(set(resolved_outputs)) != len(outputs):
        print("Verification failed: output paths must be distinct from each other and all inputs", file=sys.stderr)
        return 1
    try:
        report = verify_release(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if args.checksums:
            args.checksums.parent.mkdir(parents=True, exist_ok=True)
            records = [(Path(item["path"]), item["sha256"]) for item in report["artifacts"].values()]
            records.append((args.output, sha256(args.output.read_bytes())))
            lines = []
            for path, digest in records:
                relative = Path(os.path.relpath(path, args.checksums.parent)).as_posix()
                if "\\" in relative or "\n" in relative or "\r" in relative:
                    raise VerificationError("Checksum paths must not contain backslashes or line breaks")
                lines.append(f"{digest}  {relative}\n")
            args.checksums.write_text("".join(lines), encoding="utf-8")
        print(f"Release verified; signer SHA-256: {report['certificate_sha256']}")
        print(f"Embedded manager: {report['embedded_manager']['zip_path']}")
        print(f"Verification report: {args.output}")
        return 0
    except (VerificationError, OSError, UnicodeError, subprocess.SubprocessError) as exc:
        failure = {"schema_version": 1, "verified": False, "variant": "release",
                   "git_commit": args.commit, "error": str(exc)}
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(failure, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except OSError:
            pass
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
