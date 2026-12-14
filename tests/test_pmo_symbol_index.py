import tempfile
import unittest
from pathlib import Path
import subprocess
from tools.pmo_symbol_index import report, symbols


class SymbolIndexTests(unittest.TestCase):
    def test_decorated_async_and_nested(self):
        src = '@deco\nasync def save():\n    def nested(): pass\n    return 1\n\nclass Model:\n    pass\n'
        self.assertEqual(symbols(src), [{'name': 'save', 'start': 1, 'end': 4}, {'name': 'Model', 'start': 6, 'end': 7}])

    def test_case_insensitive_filter(self):
        self.assertEqual(symbols('def finance(): pass\ndef order(): pass\n', 'FIN'), [{'name': 'finance', 'start': 1, 'end': 1}])

    def test_worktree_report_and_no_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a.py').write_text('def save(): pass\n')
            self.assertEqual(report(['a.py'], 'save', root=root)['files'][0]['lines'], 1)
            self.assertEqual(report(['a.py'], 'other', root=root)['files'], [])

    def test_reject_outside_path(self):
        for path in ('../a.py', '/a.py', 'x.js'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                report([path])

    def test_pinned_git_ref_not_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, text=True).strip()
            git('init', '-q')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            file = root / 'a.py'
            file.write_text('def old(): pass\n')
            git('add', 'a.py')
            git('commit', '-qm', 'fixture')
            sha = git('rev-parse', 'HEAD')
            file.write_text('def new(): pass\n')
            self.assertEqual(report(['a.py'], ref=sha, root=root)['files'][0]['symbols'][0]['name'], 'old')
            self.assertEqual(report(['a.py'], root=root)['files'][0]['symbols'][0]['name'], 'new')
            self.assertEqual(file.read_text(), 'def new(): pass\n')


if __name__ == '__main__':
    unittest.main()
