from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from api import storage, service, recognition_jobs


class RecognitionScopeTests(TestCase):
    def test_owner_expiry_and_unknown(self):
        job = 'resp_fixture123'
        with TemporaryDirectory() as tmp, patch.object(storage,'DATA_DIR',Path(tmp)), patch.object(storage,'DATABASE_URL',''), \
                patch.object(service,'require_account') as account, patch.object(service,'get_order_recognition_result') as lookup:
            recognition_jobs.check(job,'owner',register=True)
            for user in ({'role':'admin','id':'other'},{'role':'ops','id':'other'},{'role':'ops'}):
                account.return_value = user
                with self.assertRaises(service.ApiError):
                    service.recognize_order_status_payload('fixture',job)
            account.return_value = {'role':'ops','id':'owner'}
            with self.assertRaises(service.ApiError):
                service.recognize_order_status_payload('fixture',job+'b')
            with patch('api.recognition_jobs.time.time',return_value=recognition_jobs.time.time()+86401):
                with self.assertRaises(service.ApiError):
                    service.recognize_order_status_payload('fixture',job)
            lookup.assert_not_called()
            lookup.return_value = {'pending':True}
            self.assertTrue(service.recognize_order_status_payload('new-session',job)['pending'])

    def test_correction_rejects_nested_values(self):
        with patch.object(service,'require_account',return_value={'role':'ops','id':'fixture'}):
            with self.assertRaises(service.ApiError):
                service.report_order_correction_payload('fixture',{'changes':{'address':{'correct':[]}}})
