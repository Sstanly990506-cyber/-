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
        self.user = {'id':'u1','username':'operator','usernameKey':'operator','password':storage.hash_password('password123'),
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


class AdminApprovalTests(AuthControlsTests):
    def setUp(self):
        super().setUp()
        self.token = storage.create_session_token(self.user)

    def test_scope_session_and_replay_are_enforced(self):
        from api import security_policy as policy
        approval = policy.issue_approval(self.token, {'scope':'backup.clear','password':'password123'})['approval']
        other = storage.create_session_token(self.user)
        for token, scope in [(other, 'backup.clear'), (self.token, 'backup.restore')]:
            with self.assertRaises(ApiError):
                policy.require_approval(token, scope, approval)
        self.assertEqual(policy.require_approval(self.token, 'backup.clear', approval)['id'], 'u1')
        with self.assertRaises(ApiError):
            policy.require_approval(self.token, 'backup.clear', approval)

    def test_wrong_password_and_non_admin_cannot_issue_approval(self):
        from api import security_policy as policy
        with self.assertRaises(ApiError) as error:
            policy.issue_approval(self.token, {'scope':'backup.clear','password':'wrong'})
        self.assertEqual(error.exception.status, 401)
        self.user['role'] = 'ops'
        token = storage.create_session_token(self.user)
        with self.assertRaises(ApiError) as error:
            policy.issue_approval(token, {'scope':'backup.clear','password':'password123'})
        self.assertEqual(error.exception.status, 403)

    def test_flask_admin_operation_requires_scoped_one_use_approval(self):
        from api_server import app
        from api import service
        client = app.test_client()
        headers = {'Authorization':'Bearer '+self.token}
        path = '/api/admin/clear-test-data'
        with patch.object(service.backup_service, 'clear_test_data', return_value={'ok':True}) as clear:
            rejected = client.post(path, headers=headers, json={})
            self.assertEqual(rejected.status_code, 403)
            self.assertTrue(rejected.json['adminApprovalRequired'])
            clear.assert_not_called()
            approval = client.post('/api/users', headers=headers, json={
                'action':'verify_admin_password','scope':'backup.clear','password':'password123'})
            self.assertEqual(approval.status_code, 200, approval.json)
            approved = {**headers, 'X-Sanqing-Approval': approval.json['approval']}
            self.assertEqual(client.post(path, headers=approved, json={}).status_code, 200)
            self.assertEqual(client.post(path, headers=approved, json={}).status_code, 403)
            clear.assert_called_once()

    def test_role_matrix_prevents_generic_audit_forgery_and_viewer_write(self):
        from api import service
        for role, entity in [('admin','audits'),('audit','audits'),('viewer','orders'),('finance','orders'),('driver','orders')]:
            with self.subTest(role=role, entity=entity), patch.object(service, 'verify_session_token',
                return_value={'role':role,'allowedViews':['ordersView','auditView','financeView']}):
                with self.assertRaises(ApiError) as caught:
                    service.upsert_entity_payload('token',entity,'record',{})
                self.assertEqual(caught.exception.status,403)
