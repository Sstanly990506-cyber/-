import json
from unittest import TestCase, mock
from urllib.parse import parse_qs
from werkzeug.datastructures import MultiDict
from api.routes import entity_list_query_args
from api._common import run_service_operation
from api.errors import ApiError


class EngineeringBoundaryTests(TestCase):
    def test_query_parity(self):
        query = parse_qs('page=2&page=3&pageSize=7&q=abc&status=done&sort=desc&afterTick=42&afterId=x&customerRole=vendor&exactName=1')
        expected = ('2','7','abc','done','desc','42','x','vendor','1')
        self.assertEqual(entity_list_query_args(query, string_defaults=True), expected)
        self.assertEqual(entity_list_query_args(MultiDict(query)), expected)

    def test_transport_defaults(self):
        self.assertEqual(entity_list_query_args({}), (1,100,'','','','','','',''))
        self.assertEqual(entity_list_query_args({}, string_defaults=True), ('1','100','','','','','','',''))

    def test_metrics_private_and_opt_in(self):
        def operation(value):
            return {'secret': value}
        with mock.patch.dict('os.environ', {'APP_API_METRICS':'1'}):
            with self.assertLogs('api._common', level='WARNING') as output:
                payload, status, timing = run_service_operation(operation, ApiError, 'private-fixture')
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'secret':'private-fixture'})
        self.assertIn('app;dur=', timing)
        event = json.loads(output.output[-1].split('API_METRIC ',1)[1])
        self.assertEqual(set(event), {'event','operation','status','duration_ms'})
        self.assertEqual(event['status'], 200)
        self.assertNotIn('private-fixture', str(event))
        with mock.patch.dict('os.environ', {'APP_API_METRICS':'0'}):
            with mock.patch('api._common.logging.getLogger') as logger:
                run_service_operation(operation, ApiError, 'private-fixture')
                logger.return_value.warning.assert_not_called()

    def test_error_metrics(self):
        def denied():
            raise ApiError('fixture denial', 403)
        with mock.patch.dict('os.environ', {'APP_API_METRICS':'1'}):
            with self.assertLogs('api._common', level='WARNING') as output:
                _, status, _ = run_service_operation(denied, ApiError)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(output.output[-1].split('API_METRIC ',1)[1])['status'], 403)
        self.assertNotIn('fixture denial', output.output[-1])
