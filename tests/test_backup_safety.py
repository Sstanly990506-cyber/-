"""Isolated failure injection; no database or network access."""
import importlib.util
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("retention", ROOT / "tools/backup_retention.py")
retention = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retention)

MOCKS = {
    "pg_dump": 'case "$MODE" in empty) exit 0;; dump_fail) printf PGDMP; exit 1;; esac; printf PGDMPfixture',
    "pg_restore": 'data=$(cat); [[ "$data" == PGDMPfixture && "$MODE" != invalid ]]',
    "gpg": '''if [[ " $* " == *" --list-keys "* ]]; then
  [[ "$MODE" != key_missing ]] || exit 1
  printf 'pub:::::::::\\nfpr:::::::::%s:\\n' "$BACKUP_FINGERPRINT"; exit 0
fi
while [[ $1 != --output ]]; do shift; done
case "$MODE" in encrypt_fail) cat >/dev/null; exit 1;; empty_cipher) cat >/dev/null; : >"$2";; *) cat >"$2";; esac''',
    "rclone": '''case "$1" in
copyto) touch "$UPLOAD_ATTEMPT"; [[ "$MODE" != upload_fail ]] || exit 1; cp "$3" "${4#*:}";;
cat) [[ "$MODE" != read_fail ]] || exit 1; if [[ "$MODE" == corrupt ]]; then printf bad; else cat "${2#*:}"; fi;;
esac''',
}


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ("bin", "state", "remote"):
            (self.root / name).mkdir()
        for name, source in MOCKS.items():
            path = self.root / "bin" / name
            path.write_text("#!/usr/bin/env bash\nset -eu\n" + source + "\n")
            path.chmod(0o700)
        self.marker = self.root / "state/last-success"
        self.attempt = self.root / "upload"
        self.env = dict(os.environ, PATH=f"{self.root}/bin:" + os.environ["PATH"],
                        PGDATABASE="fixture", PGHOST="fixture", BACKUP_FINGERPRINT="A" * 40,
                        BACKUP_REMOTE=f"fake:{self.root}/remote", BACKUP_STATE_DIR=str(self.root / "state"),
                        UPLOAD_ATTEMPT=str(self.attempt))

    def run_script(self, script, mode="success", **env):
        return subprocess.run(["bash", str(ROOT / "tools" / script)], env=dict(self.env, MODE=mode, **env),
                              capture_output=True, text=True, timeout=10)

    def test_success_and_health(self):
        result = self.run_script("backup_offsite.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.run_script("backup_health.sh").returncode, 0)

    def test_remote_audit_detects_later_corruption_or_deletion(self):
        self.assertEqual(self.run_script("backup_offsite.sh").returncode, 0)
        before = self.marker.read_bytes()
        self.assertEqual(self.run_script("backup_health.sh", BACKUP_VERIFY_REMOTE="1").returncode, 0)
        archive = next((self.root / "remote").iterdir())
        archive.write_bytes(b"damaged")
        self.assertNotEqual(self.run_script("backup_health.sh", BACKUP_VERIFY_REMOTE="1").returncode, 0)
        archive.unlink()
        self.assertNotEqual(self.run_script("backup_health.sh", BACKUP_VERIFY_REMOTE="1").returncode, 0)
        self.assertEqual(self.marker.read_bytes(), before)

    def test_legacy_marker_is_freshness_only(self):
        self.assertEqual(self.run_script("backup_offsite.sh").returncode, 0)
        self.marker.write_text(" ".join(self.marker.read_text().split()[:3]) + "\n")
        self.assertEqual(self.run_script("backup_health.sh").returncode, 0)
        self.assertNotEqual(self.run_script("backup_health.sh", BACKUP_VERIFY_REMOTE="1").returncode, 0)

    def test_concurrent_backup_is_rejected(self):
        import fcntl
        with (self.root / "state/backup.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertNotEqual(self.run_script("backup_offsite.sh").returncode, 0)
            self.assertFalse(self.attempt.exists())

    @unittest.skipUnless(shutil.which("gpg") and shutil.which("gpgconf"), "GPG unavailable")
    def test_real_gpg_roundtrip_with_mock_database_and_remote(self):
        (self.root / "bin/gpg").unlink()
        home = self.root / "gpg-home"
        home.mkdir(mode=0o700)
        self.env["GNUPGHOME"] = str(home)
        self.addCleanup(subprocess.run, ["gpgconf", "--kill", "all"], env=self.env, capture_output=True)
        subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                        "--quick-generate-key", "Backup Fixture <fixture@example.invalid>", "rsa2048", "encr", "1d"],
                       env=self.env, check=True, capture_output=True, timeout=30)
        keys = subprocess.check_output(["gpg", "--batch", "--with-colons", "--list-keys"], env=self.env, text=True)
        self.env["BACKUP_FINGERPRINT"] = next(line.split(":")[9] for line in keys.splitlines() if line.startswith("fpr:"))
        result = self.run_script("backup_offsite.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        archive = next((self.root / "remote").iterdir())
        self.assertNotEqual(archive.read_bytes(), b"PGDMPfixture")
        decrypted = subprocess.check_output(["gpg", "--batch", "--decrypt", str(archive)], env=self.env, stderr=subprocess.PIPE)
        self.assertEqual(decrypted, b"PGDMPfixture")
        self.assertEqual(self.run_script("backup_health.sh", BACKUP_VERIFY_REMOTE="1").returncode, 0)

    def test_invalid_or_empty_never_uploads(self):
        for mode in ("empty", "dump_fail", "invalid", "key_missing", "encrypt_fail", "empty_cipher"):
            with self.subTest(mode=mode):
                self.assertNotEqual(self.run_script("backup_offsite.sh", mode).returncode, 0)
                self.assertFalse(self.attempt.exists())
                self.assertFalse(self.marker.exists())

    def test_remote_failure_does_not_replace_success(self):
        self.assertEqual(self.run_script("backup_offsite.sh").returncode, 0)
        before = self.marker.read_bytes()
        for mode in ("upload_fail", "read_fail", "corrupt"):
            with self.subTest(mode=mode):
                self.assertNotEqual(self.run_script("backup_offsite.sh", mode).returncode, 0)
                self.assertEqual(self.marker.read_bytes(), before)

    def test_health_missing_stale_future_and_malformed(self):
        self.assertNotEqual(self.run_script("backup_health.sh").returncode, 0)
        now = int(time.time())
        name = "sanqing-20261214T010000Z-012345abcdef.dump.gpg"
        for value in (f"{now-100000} {now-99999} {name}\n", f"{now+1} {now+2} {name}\n", "invalid\n"):
            with self.subTest(value=value):
                self.marker.write_text(value)
                self.assertNotEqual(self.run_script("backup_health.sh").returncode, 0)

    def test_retention_keeps_newest_and_ignores_unknown(self):
        def name(stamp):
            return f"sanqing-{stamp}Z-012345abcdef.dump.gpg"
        recent, weekly, duplicate, old, future = map(name, ("20261214T000000", "20261130T000000", "20261129T170000", "20240101T000000", "20270101T000000"))
        keep, review, ignored = retention.classify([recent, weekly, duplicate, old, future, "other"], datetime(2026, 12, 14, 12, tzinfo=timezone.utc))
        self.assertEqual(set(keep), {recent, weekly})
        self.assertEqual(set(review), {duplicate, old})
        self.assertEqual(set(ignored), {future, "other"})

    def test_retention_unverified_and_pinned_are_never_candidates(self):
        now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        recent = "sanqing-20261214T000000Z-012345abcdef.dump.gpg"
        pinned = "sanqing-20240101T000000Z-012345abcdef.dump.gpg"
        unknown = "sanqing-20230101T000000Z-012345abcdef.dump.gpg"
        keep, review, hold, ignored = retention.classify_verified([recent, pinned, unknown], [recent, pinned], [pinned], now)
        self.assertEqual(set(keep), {recent, pinned})
        self.assertEqual(review, [])
        self.assertEqual(hold, [unknown])
        self.assertEqual(ignored, [])
        self.assertEqual(retention.classify_verified([recent, pinned], [], [], now)[1], [])

    def test_alert_journal_only_and_mock_delivery(self):
        mail = self.root / "bin/sendmail"
        out = self.root / "mail"
        mail.write_text('#!/usr/bin/env bash\nset -eu\ncat >"$MOCK_MAIL"\n')
        mail.chmod(0o700)
        env = dict(self.env, MOCK_MAIL=str(out), BACKUP_ALERT_EMAIL="")
        command = ["bash", str(ROOT / "tools/backup_alert.sh"), "audit"]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn("journal only", result.stderr)
        self.assertFalse(out.exists())
        env["BACKUP_ALERT_EMAIL"] = "operator@example.invalid"
        self.assertEqual(subprocess.run(command, env=env, capture_output=True).returncode, 0)
        body = out.read_text()
        self.assertIn("To: operator@example.invalid", body)
        self.assertIn("Subject: SANQING-OPS backup failure (audit)", body)
        self.assertNotIn(self.env["BACKUP_FINGERPRINT"], body)

    def test_alert_rejects_injection_and_propagates_delivery_failure(self):
        mail = self.root / "bin/sendmail"
        mail.write_text("#!/bin/sh\nexit 7\n")
        mail.chmod(0o700)
        command = ["bash", str(ROOT / "tools/backup_alert.sh"), "backup"]
        for recipient in ("operator@example.invalid\nBcc: other@example.invalid", "-t", "bad"):
            with self.subTest(recipient=recipient):
                result = subprocess.run(command, env=dict(self.env, BACKUP_ALERT_EMAIL=recipient), capture_output=True)
                self.assertEqual(result.returncode, 2)
        result = subprocess.run(command, env=dict(self.env, BACKUP_ALERT_EMAIL="operator@example.invalid"), capture_output=True)
        self.assertEqual(result.returncode, 7)


if __name__ == "__main__":
    unittest.main()
