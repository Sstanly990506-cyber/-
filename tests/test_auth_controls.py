"""Persistent authentication controls, including cross-process state."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from api import security_controls as controls, storage
from api.errors import ApiError


class AuthControlsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        for key, value in [('DATA_DIR', Path(temporary.name)), ('DATABASE_URL', '')]:
            item = patch.object(storage, key, value)
            item.start()
            self.addCleanup(item.stop)
        self.user = {'id':'u1','username':'operator','password':storage.hash_password('password123'),
                     'role':'admin','allowedViews':[], 'sessionVersion':'v1'}
        item = patch.object(storage, 'read_users', return_value=[self.user])
        item.start()
        self.addCleanup(item.stop)

    def test_logout_revokes_only_session_family_including_finance_token(self):
        first = storage.create_session_token(self.user)
        second = storage.create_session_token(self.user)
        with patch.object(storage, '_finance_revision', return_value='test'):
            upgraded = storage.create_session_token(storage.verify_session_token(first), finance_unlocked=True)
            storage.revoke_session(upgraded)
            self.assertIsNone(storage.verify_session_token(first))
            self.assertIsNone(storage.verify_session_token(upgraded))
            self.assertIsNotNone(storage.verify_session_token(second))

    def test_rate_limit_shared_and_resets_after_window(self):
        with patch.object(controls.time, 'time', return_value=1000), patch.object(controls, 'ACCOUNT_LIMIT', 2):
            controls.check_attempt('login', 'same', 'peer-a')
            controls.check_attempt('login', 'same', 'peer-b')
            with self.assertRaises(ApiError) as caught:
                controls.check_attempt('login', 'same', 'peer-c')
            self.assertEqual(caught.exception.status, 429)
        with patch.object(controls.time, 'time', return_value=1301):
            controls.check_attempt('login', 'same', 'peer-a')
