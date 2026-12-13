"""Fresh administrator verification must not be bypassed by a bearer token."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import service, storage, auth_attempts
from api.routes import resolve_post_route


class AdminConfirmationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.account = {'id':'fixture-admin','username':'fixture','role':'admin'}
        for target, key, value in (
            (storage,'DATA_DIR',Path(temp.name)), (storage,'DATABASE_URL',''),
            (service,'verify_session_token',lambda token:self.account if token=='fixture' else None),
            (service,'authenticate_user',lambda user,password:self.account if user=='fixture' and password=='fixture-valid' else None),
        ):
            p=patch.object(target,key,value)
            p.start()
            self.addCleanup(p.stop)

    def call(self,path,payload):
        operation,args=resolve_post_route(path,'fixture',payload,'127.0.0.1')
        return operation(*args)

    def test_all_sensitive_routes_reject_missing_and_wrong_password(self):
        cases=[
            ('/api/users',{'action':'create_account'},'api.service.register_user'),
            ('/api/users',{'action':'update_account_permissions'},'api.service.update_user_permissions'),
            ('/users',{'action':'change_finance_password'},'api.service.change_finance_module_password'),
            ('/api/admin/clear-test-data',{'confirm':'清空全部營運資料'},'api.backup_service.clear_test_data'),
            ('/api/admin/restore',{'confirm':'還原備份'},'api.backup_service.restore_backup'),
        ]
        for path,payload,target in cases:
            with self.subTest(path=path,action=payload), patch(target) as operation:
                with self.assertRaises(service.ApiError) as missing:
                    self.call(path,payload)
                self.assertEqual(missing.exception.status,400)
                with self.assertRaises(service.ApiError) as wrong:
                    self.call(path,{**payload,'adminPassword':'fixture-wrong'})
                self.assertIn(wrong.exception.status,(403,429))
                operation.assert_not_called()

    def test_same_account_and_fresh_session_required_before_mutation(self):
        payload={'confirm':'清空全部營運資料','adminPassword':'fixture-valid'}
        with patch('api.backup_service.clear_test_data',return_value={'ok':True}) as clear:
            self.assertEqual(self.call('/api/admin/clear-test-data',payload),{'ok':True})
            clear.assert_called_once()
        with patch.object(service,'authenticate_user',return_value={'id':'other','role':'admin'}), \
             patch('api.backup_service.clear_test_data') as clear, self.assertRaises(service.ApiError) as wrong:
            self.call('/api/admin/clear-test-data',payload)
        self.assertEqual(wrong.exception.status,403)
        clear.assert_not_called()
        with patch.object(service,'verify_session_token',side_effect=[self.account,None]), \
             patch('api.backup_service.clear_test_data') as clear, self.assertRaises(service.ApiError) as expired:
            self.call('/api/admin/clear-test-data',payload)
        self.assertEqual(expired.exception.status,403)
        clear.assert_not_called()

    def test_reauthentication_uses_existing_login_attempt_budget(self):
        for _ in range(5):
            with self.assertRaises(service.ApiError):
                self.call('/api/admin/clear-test-data',{'adminPassword':'wrong'})
        with self.assertRaises(service.ApiError) as limited:
            self.call('/api/admin/clear-test-data',{'adminPassword':'fixture-valid'})
        self.assertEqual(limited.exception.status,429)
        with self.assertRaises(service.ApiError) as login_limited:
            auth_attempts.verify('login','fixture','127.0.0.1',lambda: True)
        self.assertEqual(login_limited.exception.status,429)
