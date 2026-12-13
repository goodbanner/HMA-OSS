#!/usr/bin/env python3
"""Synthetic artifact tests; the executable fixture is not a real APK signer."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

import verify_release as verifier


CERTIFICATE = b"\x30\x07\x04\x05\x00\x7f\x80\xfe\xff"
FINGERPRINT = hashlib.sha256(CERTIFICATE).hexdigest()


def archive_bytes(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return output.getvalue()


def signer_output(digest=FINGERPRINT, v2=True, v3=False):
    return ("Verifies\n"
            "Verified using v1 scheme (JAR signing): true\n"
            f"Verified using v2 scheme (APK Signature Scheme v2): {str(v2).lower()}\n"
            f"Verified using v3 scheme (APK Signature Scheme v3): {str(v3).lower()}\n"
            "Number of signers: 1\n"
            f"Signer #1 certificate SHA-256 digest: {digest}\n")


class VerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.apk = self.root / "HMA-OSS-test-release.apk"
        self.module = self.root / "HMA-OSS-ZYGISK-test-release.zip"
        self.magic = self.root / "Magic.java"
        self.certificate = self.root / "signer.der"
        self.apksigner = self.root / "apksigner"
        self.output = self.root / "verification.json"
        self.checksums = self.root / "SHA256SUMS"
        self.apk.write_bytes(archive_bytes([("AndroidManifest.xml", "synthetic"), ("classes.dex", b"dex")]))
        self.certificate.write_bytes(CERTIFICATE)
        numbers = ",".join(str(byte if byte < 128 else byte - 256) for byte in CERTIFICATE)
        self.magic.write_text(f"public final class Magic {{ public static final byte[] magicNumbers = {{{numbers}}}; }}")
        self.module_prop = "id=hma_oss_zygisk\nversion=test\nversionCode=123\n"
        self.write_module()
        self.write_signer()

    def write_module(self, entries=None):
        self.module.write_bytes(archive_bytes(entries if entries is not None else [
            ("module.prop", self.module_prop), ("classes.dex", b"module dex"), ("manager.apk", self.apk.read_bytes()),
        ]))

    def write_signer(self, output=None, exit_code=0):
        output = signer_output() if output is None else output
        self.apksigner.write_text(
            f"#!{sys.executable}\nimport sys\n"
            "assert sys.argv[1:4] == ['verify', '--verbose', '--print-certs']\n"
            f"print({output!r})\nsys.exit({exit_code})\n"
        )
        self.apksigner.chmod(0o700)

    def args(self, *extra):
        return verifier.build_parser().parse_args([
            "--apk", str(self.apk), "--module", str(self.module), "--magic", str(self.magic),
            "--certificate", str(self.certificate), "--apksigner", str(self.apksigner),
            "--output", str(self.output), "--commit", "a" * 40, *extra,
        ])

    def assert_rejected(self, text):
        with self.assertRaisesRegex(verifier.VerificationError, text):
            verifier.verify_release(self.args())

    def test_complete_root_manager_release(self):
        report = verifier.verify_release(self.args())
        self.assertTrue(report["verified"])
        self.assertEqual(report["variant"], "release")
        self.assertEqual(report["git_commit"], "a" * 40)
        self.assertEqual(report["certificate_sha256"], FINGERPRINT)
        self.assertEqual(report["magic_certificate_sha256"], FINGERPRINT)
        self.assertEqual(report["embedded_manager"]["zip_path"], "manager.apk")
        self.assertEqual(report["embedded_manager"]["sha256"], hashlib.sha256(self.apk.read_bytes()).hexdigest())

    def test_nested_apk_manager(self):
        inner = archive_bytes([("assets/manager.apk", self.apk.read_bytes())])
        self.write_module([("module.prop", self.module_prop), ("payload.apk", inner)])
        report = verifier.verify_release(self.args())
        self.assertEqual(report["embedded_manager"]["zip_path"], "payload.apk!/assets/manager.apk")

    def test_signed_magic_roundtrip(self):
        self.assertEqual(verifier.magic_certificate(self.magic.read_text()), CERTIFICATE)

    def test_bad_magic_values_and_declarations(self):
        for content in ("", "byte[] magicNumbers={};", "byte[] magicNumbers={128};",
                        "byte[] magicNumbers={-129};", "byte[] magicNumbers={1 + 2};",
                        "byte[] magicNumbers={1}; byte[] magicNumbers={2};"):
            with self.subTest(content=content), self.assertRaises(verifier.VerificationError):
                verifier.magic_certificate(content)

    def test_magic_certificate_mismatch(self):
        self.magic.write_text("byte[] magicNumbers={48, 0};")
        self.assert_rejected("Magic certificate bytes differ")

    def test_actual_signer_certificate_mismatch(self):
        self.write_signer(signer_output("0" * 64))
        self.assert_rejected("Manager APK signer differs")

    def test_pem_is_not_der(self):
        self.certificate.write_bytes(b"-----BEGIN CERTIFICATE-----\nsynthetic\n")
        self.assert_rejected("public DER")

    def test_signature_scheme_v3_is_accepted(self):
        self.write_signer(signer_output(v2=False, v3=True))
        self.assertTrue(verifier.verify_release(self.args())["apksigner"]["schemes"]["3"])

    def test_build_tools_37_single_signer_labels(self):
        for label, v2, v3 in (("V2 Signer:", True, False),
                              ("V3.0 Signer:", False, True),
                              ("V3.0 Signer: (minSdkVersion=28, maxSdkVersion=2147483647)", False, True)):
            with self.subTest(label=label):
                output = signer_output(v2=v2, v3=v3).replace("Signer #1", label)
                self.write_signer(output)
                self.assertEqual(verifier.verify_release(self.args())["certificate_sha256"], FINGERPRINT)

    def test_real_build_tools_37_output(self):
        # Captured using Google's Build Tools 37.0.0 on an RSA-signed test ZIP.
        output = (Path(__file__).parent / "fixtures" / "apksigner-37.0.0.txt").read_text()
        digest, schemes = verifier.parse_apksigner(output)
        self.assertEqual(digest, "c7c82458a1b761a16a0edff7a4b4d04b926d0b85678ee4bd5ee26d5c46f8c855")
        self.assertTrue(schemes["3"])
        self.assertFalse(schemes["2"])

    def test_real_build_tools_37_ci_manager_output(self):
        # Actual manager output from GitHub Actions run 49051147405, attempt 2.
        output = (Path(__file__).parent / "fixtures" / "apksigner-37.0.0-manager.txt").read_text()
        digest, schemes = verifier.parse_apksigner(output)
        self.assertEqual(digest, "f14390ddfa7d7dc5d25fa0d84bbb26150a246c7a9fa5ad2fbf71f202c98db0c0")
        self.assertTrue(schemes["2"])
        self.assertFalse(schemes["3"])

    def test_colon_hex_crlf_and_source_stamp_do_not_change_signer(self):
        digest = ":".join(FINGERPRINT[i:i + 2].upper() for i in range(0, 64, 2))
        output = signer_output(digest).replace("Signer #1", "Signer #1:")
        output += f"Signer #1: public key SHA-256 digest: {'0' * 64}\n"
        output += f"Source Stamp Signer: certificate SHA-256 digest: {'0' * 64}\n"
        self.assertEqual(verifier.parse_apksigner(output.replace("\n", "\r\n"))[0], FINGERPRINT)

    def test_signer_count_must_be_present_once(self):
        for replacement in ("", "Number of signers: 1\nNumber of signers: 1\n",
                            "Number of signers: 2\n", "Number of signers: unknown\n"):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(
                    verifier.VerificationError, "exactly one"):
                verifier.parse_apksigner(signer_output().replace("Number of signers: 1\n", replacement))

    def test_mixed_or_unknown_signer_labels_are_rejected(self):
        for label in ("V2 Signer #2:", "V3.0 Signer:", "Unknown Signer:"):
            with self.subTest(label=label), self.assertRaisesRegex(verifier.VerificationError, "exactly one"):
                verifier.parse_apksigner(signer_output() + f"{label} certificate SHA-256 digest: {FINGERPRINT}\n")
        with self.assertRaisesRegex(verifier.VerificationError, "Unsupported APK signer label"):
            verifier.parse_apksigner(signer_output().replace("Signer #1", "Unknown Signer:"))

    def test_rotation_and_hybrid_schemes_are_rejected(self):
        for version in ("3.1", "3.2"):
            output = signer_output(v3=True) + f"Verified using v{version} scheme: true\n"
            with self.subTest(version=version), self.assertRaisesRegex(verifier.VerificationError, "not supported"):
                verifier.parse_apksigner(output)

    def test_scheme_label_must_match_verified_scheme(self):
        for output in (signer_output(v3=False).replace("Signer #1", "V3.0 Signer:"),
                       signer_output(v2=False, v3=True).replace("Signer #1", "V2 Signer:")):
            with self.subTest(output=output), self.assertRaisesRegex(verifier.VerificationError, "requires a verified"):
                verifier.parse_apksigner(output)

    def test_malformed_signer_digest_is_rejected(self):
        for digest in ("", "0" * 63, "g" * 64, FINGERPRINT + " unexpected"):
            with self.subTest(digest=digest), self.assertRaisesRegex(verifier.VerificationError, "invalid certificate"):
                verifier.parse_apksigner(signer_output(digest))

    def test_v1_only_signature_is_rejected(self):
        self.write_signer(signer_output(v2=False))
        self.assert_rejected("scheme v2 or newer")

    def test_signer_process_failure_is_rejected(self):
        self.write_signer(exit_code=1)
        self.assert_rejected("verification failed \\(1\\)")

    def test_signer_parse_failure_preserves_tool_and_public_output(self):
        output = signer_output().replace("Signer #1 certificate", "Unrecognized signer certificate")
        self.write_signer(output)
        with self.assertRaises(verifier.VerificationError) as failure:
            verifier.verify_release(self.args())
        self.assertIn(str(self.apksigner), str(failure.exception))
        self.assertIn(output, str(failure.exception))

    def test_multiple_and_missing_signers_are_rejected(self):
        for text in (signer_output() + f"Signer #2 certificate SHA-256 digest: {FINGERPRINT}\n",
                     signer_output().replace("Number of signers: 1", "Number of signers: 2"),
                     signer_output().replace(f"Signer #1 certificate SHA-256 digest: {FINGERPRINT}\n", "")):
            with self.subTest(text=text), self.assertRaisesRegex(verifier.VerificationError, "exactly one"):
                verifier.parse_apksigner(text)

    def test_missing_embedded_manager(self):
        self.write_module([("module.prop", self.module_prop)])
        self.assert_rejected("found 0")

    def test_tampered_embedded_manager(self):
        self.write_module([("module.prop", self.module_prop), ("manager.apk", b"tampered")])
        self.assert_rejected("Embedded manager.apk bytes differ")

    def test_conflicting_manager_locations(self):
        inner = archive_bytes([("assets/manager.apk", self.apk.read_bytes())])
        self.write_module([("module.prop", self.module_prop), ("manager.apk", self.apk.read_bytes()),
                           ("payload.apk", inner)])
        self.assert_rejected("found 2")

    def test_duplicate_zip_entry(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.write_module([("module.prop", self.module_prop), ("manager.apk", self.apk.read_bytes()),
                               ("manager.apk", b"different")])
        self.assert_rejected("Duplicate ZIP entry")

    def test_noncanonical_zip_entry(self):
        self.write_module([("module.prop", self.module_prop), ("../manager.apk", self.apk.read_bytes())])
        self.assert_rejected("Non-canonical ZIP entry")

    def test_corrupted_zip_entry(self):
        self.write_module([("module.prop", self.module_prop), ("manager.apk", self.apk.read_bytes()),
                           ("payload.bin", b"unique payload")])
        self.module.write_bytes(self.module.read_bytes().replace(b"unique payload", b"broken payload", 1))
        self.assert_rejected("ZIP CRC verification failed")

    def test_zip_resource_limits(self):
        for name, limit in (("MAX_ZIP_ENTRIES", 2), ("MAX_UNCOMPRESSED_BYTES", 10)):
            with self.subTest(limit=name), mock.patch.object(verifier, name, limit):
                self.assert_rejected("resource limits")

    def test_zip_nesting_limit(self):
        inner = archive_bytes([("assets/manager.apk", self.apk.read_bytes())])
        self.write_module([("module.prop", self.module_prop), ("payload.apk", inner)])
        with mock.patch.object(verifier, "MAX_ZIP_DEPTH", 0):
            self.assert_rejected("nesting exceeds")

    def test_invalid_nested_archive(self):
        self.write_module([("module.prop", self.module_prop), ("payload.apk", b"not a zip")])
        self.assert_rejected("Invalid module archive")

    def test_wrong_module_id(self):
        self.module_prop = self.module_prop.replace("hma_oss_zygisk", "other")
        self.write_module()
        self.assert_rejected("unexpected or missing id")

    def write_metadata(self, variant="release", version_name="test", version_code=123):
        (self.root / "output-metadata.json").write_text(json.dumps({
            "variantName": variant, "applicationId": "org.frknkrc44.hma_oss",
            "elements": [{"outputFile": self.apk.name, "versionName": version_name, "versionCode": version_code}],
        }))

    def test_agp_release_metadata_and_versions(self):
        self.write_metadata()
        release = verifier.verify_release(self.args())["release"]
        self.assertEqual(release["version_name"], "test")
        self.assertEqual(release["version_code"], 123)
        self.assertEqual(release["application_id"], "org.frknkrc44.hma_oss")

    def test_debug_metadata_is_rejected(self):
        self.write_metadata(variant="debug")
        self.assert_rejected("variantName is not release")

    def test_debug_filenames_are_rejected(self):
        self.apk = self.root / "HMA-OSS-test-debug.apk"
        self.assert_rejected("Only original")

    def test_manager_module_version_mismatch(self):
        self.write_metadata(version_name="wrong")
        self.assert_rejected("Manager and module version differ")

    def test_cli_report_and_recheckable_checksums(self):
        argv = ["--apk", str(self.apk), "--module", str(self.module), "--magic", str(self.magic),
                "--certificate", str(self.certificate), "--apksigner", str(self.apksigner),
                "--output", str(self.output), "--checksums", str(self.checksums)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(verifier.main(argv), 0)
        self.assertTrue(json.loads(self.output.read_text())["verified"])
        lines = self.checksums.read_text().splitlines()
        self.assertEqual(len(lines), 5)
        for line in lines:
            digest, path = line.split("  ", 1)
            self.assertEqual(hashlib.sha256((self.root / path).read_bytes()).hexdigest(), digest)

    def test_cli_failure_report(self):
        self.write_module([("module.prop", self.module_prop)])
        args = self.args()
        argv = [item for key, value in vars(args).items() if value is not None
                for item in ("--" + key, str(value))]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(verifier.main(argv), 1)
        report = json.loads(self.output.read_text())
        self.assertFalse(report["verified"])
        self.assertIn("found 0", report["error"])

    def test_output_does_not_overwrite_an_input(self):
        before = self.apk.read_bytes()
        args = self.args()
        args.output = self.apk
        argv = [item for key, value in vars(args).items() if value is not None
                for item in ("--" + key, str(value))]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(verifier.main(argv), 1)
        self.assertEqual(self.apk.read_bytes(), before)

    def test_output_does_not_overwrite_agp_metadata(self):
        self.write_metadata()
        metadata = self.root / "output-metadata.json"
        before = metadata.read_bytes()
        args = self.args()
        args.output = metadata
        argv = [item for key, value in vars(args).items() if value is not None
                for item in ("--" + key, str(value))]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(verifier.main(argv), 1)
        self.assertEqual(metadata.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
