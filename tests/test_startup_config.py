"""Exercise cold imports in clean child environments without opening a database."""
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import quote


class StartupConfigTests(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_urlsafe(32)
        self.password = secrets.token_urlsafe(32) + '@'
        self.url = 'postgresql://fixture:' + quote(self.password, safe='') + '@db.invalid/test'

    def start(self, *, module='api.storage', error=None, **env):
        with tempfile.TemporaryDirectory() as tmp:
            probe = f'import {module}; from api import storage; print(storage.get_storage_mode(), storage.SESSION_SECRET_SOURCE)'
            result = subprocess.run(
                [sys.executable, '-c', probe], cwd=Path(__file__).resolve().parents[1],
                env={'PATH': os.defpath, 'APP_DATA_DIR': tmp, **env},
                text=True, capture_output=True, timeout=15)
            output = result.stdout + result.stderr
            for marker in (self.key, self.password, quote(self.password, safe=''), 'db.invalid'):
                self.assertFalse(marker in output, 'configuration value leaked in startup output')
            if env.get('APP_SESSION_SECRET', '').strip():
                self.assertFalse(env['APP_SESSION_SECRET'] in output, 'signing secret in startup output')
            self.assertEqual(list(Path(tmp).iterdir()), [])
            if error:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

    def test_no_json_fallback_at_either_server_entry(self):
        for module in ('api.index', 'api.http_server'):
            with self.subTest(module=module):
                self.start(module=module, VERCEL='1', APP_SESSION_SECRET=self.key, error='DATABASE_URL')

    def test_production_rejects_invalid_database_without_disclosing_values(self):
        for url in ('   ', 'sqlite:///db.invalid', 'postgresql://', self.url.replace('/test', ':bad/test'),
                    self.url + '?port=65536', self.url + '?unknown_option=hidden', 'postgres://[db.invalid'):
            with self.subTest():
                self.start(APP_ENV='production', APP_SESSION_SECRET=self.key, DATABASE_URL=url, error='DATABASE_URL')

    def test_production_rejects_missing_weak_or_reused_signing_keys(self):
        for key in (None, ' '*40, secrets.token_hex(12), 'x'*48, 'sample'*8, self.url, self.password,
                    hashlib.sha256(self.url.encode()).hexdigest()):
            with self.subTest():
                env = {} if key is None else {'APP_SESSION_SECRET': key}
                self.start(VERCEL_ENV='production', APP_ENV='test', DATABASE_URL=self.url,
                           error='APP_SESSION_SECRET', **env)

    def test_valid_production_does_not_connect_at_import(self):
        for settings in (dict(VERCEL_ENV='production', APP_SESSION_SECRET=self.key),
                         dict(APP_ENV='prod', SESSION_SECRET=self.key),
                         dict(VERCEL_TARGET_ENV='production', APP_SESSION_SECRET=self.key)):
            with self.subTest():
                self.assertEqual(self.start(module='api.index', DATABASE_URL=self.url, **settings),
                                 'postgresql environment')

    def test_local_and_test_modes_keep_existing_defaults(self):
        self.assertEqual(self.start(), 'local-json runtime-random')
        self.assertEqual(self.start(VERCEL='1', VERCEL_ENV='development'), 'local-json runtime-random')
        self.assertEqual(self.start(VERCEL='1', VERCEL_ENV='preview'), 'local-json runtime-random')
        self.assertEqual(self.start(APP_ENV='test', DATABASE_URL=self.url), 'postgresql database-derived')
        self.assertEqual(self.start(SESSION_SECRET='fixture'), 'local-json environment')
