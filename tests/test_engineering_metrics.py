import json
from unittest import TestCase
from tools.summarize_api_metrics import summarize, parse_event


def metric(operation='health_payload', status=200, duration=10):
    return 'INFO API_METRIC ' + json.dumps({'event':'api_service_result', 'operation':operation,
                                            'status':status,'duration_ms':duration})


class EngineeringMetricTests(TestCase):
    def test_grouped_error_rate_and_nearest_rank_p95(self):
        lines = [metric(duration=i) for i in range(1, 21)] + [metric('other', 503, 100)]
        summary = summarize(lines)
        self.assertEqual(summary['overall']['requests'],21)
        self.assertEqual(summary['overall']['errors5xx'],1)
        self.assertAlmostEqual(summary['overall']['errorRate'],1/21,places=6)
        self.assertEqual(summary['operations']['health_payload']['p95Ms'],19)
        self.assertEqual(summary['operations']['other']['errorRate'],1)
        self.assertEqual(summary['overall']['p95Ms'],20)

    def test_empty_input_never_reports_false_success(self):
        summary = summarize(['not a metric'])
        self.assertIsNone(summary['overall']['errorRate'])
        self.assertIsNone(summary['overall']['p95Ms'])

    def test_invalid_lines_and_private_content_are_not_echoed(self):
        invalid = ['API_METRIC not json private-fixture',metric('private-fixture'),metric(status=True),
                   metric(duration=float('nan')),metric(duration=-1),metric(status=999)]
        for line in invalid:
            self.assertIsNone(parse_event(line))
        result = summarize(invalid + [metric()])
        self.assertEqual(result['rejectedMetricLines'],len(invalid))
        self.assertEqual(result['overall']['requests'],1)
        self.assertNotIn('private-fixture',json.dumps(result))
