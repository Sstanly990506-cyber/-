import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('integration_overlap', Path(__file__).resolve().parents[1] / 'tools/integration_overlap.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class IntegrationOverlapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.base = self.make_commit('a\nb\nc\nd\n')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root).decode().strip()

    def make_commit(self, content, filename='sample.txt'):
        (self.root / filename).write_text(content)
        self.git('add', '--', filename)
        self.git('commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def branch(self, content):
        self.git('checkout', '-q', '--detach', self.base)
        return self.make_commit(content)

    def report(self, *refs):
        return module.audit(self.base, list(refs), self.root)

    def test_conflicting_replacement(self):
        a, b = self.branch('a\nB\nc\nd\n'), self.branch('a\nX\nc\nd\n')
        self.assertTrue(self.report(a, b)['requires_line_review'])

    def test_disjoint_edits(self):
        a, b = self.branch('A\nb\nc\nd\n'), self.branch('a\nb\nc\nD\n')
        report = self.report(a, b)
        self.assertEqual(len(report['shared_files']), 1)
        self.assertFalse(report['requires_line_review'])
        self.assertFalse(report['integration_tested'])

    def test_insert_at_same_offset(self):
        a, b = self.branch('a\nx\nb\nc\nd\n'), self.branch('a\ny\nb\nc\nd\n')
        self.assertTrue(self.report(a, b)['requires_line_review'])

    def test_duplicate_refs_rejected(self):
        a = self.branch('A\nb\nc\nd\n')
        with self.assertRaises(ValueError):
            self.report(a, a)

    def test_identical_edits_not_conflict(self):
        a = self.branch('A\nb\nc\nd\n')
        self.git('checkout', '-q', '--detach', self.base)
        self.make_commit('extra\n', 'other.txt')
        b = self.make_commit('A\nb\nc\nd\n')
        self.assertFalse(self.report(a, b)['requires_line_review'])


if __name__ == '__main__':
    unittest.main()
