import unittest
from datetime import datetime, timedelta, timezone

from tools.plan_backup_retention import retention_plan


def name(instant, suffix='000000000001'):
    return 'sanqing-' + instant.strftime('%Y%m%dT%H%M%SZ') + '-' + suffix + '.dump.gpg'


class BackupRetentionTests(unittest.TestCase):
    def test_overlapping_windows_use_calendar_buckets_and_keep_latest(self):
        now = datetime(2026,12,13,12,tzinfo=timezone.utc)
        names = [name(now-timedelta(days=i)) for i in range(500)]
        plan = retention_plan(names,now)
        self.assertTrue(plan['dryRun'])
        self.assertEqual(sum('daily' in why for why in plan['keep'].values()),30)
        self.assertEqual(sum('weekly' in why for why in plan['keep'].values()),12)
        self.assertEqual(sum('monthly' in why for why in plan['keep'].values()),12)
        self.assertEqual(set(plan['keep']) | set(plan['reviewCandidates']),set(names))
        self.assertFalse(set(plan['keep']) & set(plan['reviewCandidates']))
        self.assertIn(name(now),plan['keep'])

    def test_taipei_day_boundary_and_unrecognized_names(self):
        now = datetime(2026,12,13,1,tzinfo=timezone.utc)
        earlier = name(datetime(2026,12,12,15,59,tzinfo=timezone.utc))
        later = name(datetime(2026,12,12,16,0,tzinfo=timezone.utc))
        same_day = name(datetime(2026,12,12,17,0,tzinfo=timezone.utc))
        untouched = ['unknown.gpg','../other.dump.gpg','sanqing-20260230T000000Z-000000000001.dump.gpg',name(now+timedelta(days=1))]
        plan = retention_plan([earlier,later,same_day,*untouched],now)
        self.assertIn('daily',plan['keep'][earlier])
        self.assertIn('daily',plan['keep'][same_day])
        self.assertIn(later,plan['reviewCandidates'])
        self.assertCountEqual(plan['untouched'],untouched)

    def test_keep_latest_even_if_every_backup_is_old(self):
        now = datetime(2026,12,13,tzinfo=timezone.utc)
        latest = name(now-timedelta(days=800))
        older = name(now-timedelta(days=900))
        plan = retention_plan([latest,older,latest],now)
        self.assertEqual(plan['keep'],{latest:['newest']})
        self.assertEqual(plan['reviewCandidates'],[older])
        self.assertEqual(retention_plan([],now)['keep'],{})
        with self.assertRaises(ValueError):
            retention_plan([],datetime(2026,12,13))
