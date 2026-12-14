"""Read-only Git audit of overlapping edits against one explicit common base."""
import argparse
import itertools
import json
import re
import subprocess

HUNK = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@')


def git(*args, cwd=None):
    return subprocess.check_output(['git', *args], cwd=cwd)


def commit(ref, cwd=None):
    return git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}', cwd=cwd).decode().strip()


def hunks(patch):
    result = []
    for line in patch.splitlines():
        match = HUNK.match(line)
        if match:
            start = int(match[1])
            count = int(match[2]) if match[2] is not None else 1
            start = start - 1 if count else start
            result.append({'start': start, 'end': start + count, 'edit': []})
        elif result and (line.startswith(('+', '-', '\\'))):
            result[-1]['edit'].append(line)
    return result


def intersects(a, b):
    x, y = a['start'], a['end']
    u, v = b['start'], b['end']
    if x == y:
        return u <= x <= v
    if u == v:
        return x <= u <= y
    return max(x, u) < min(y, v)


def audit(base_ref, refs, cwd=None):
    base = commit(base_ref, cwd)
    heads = {ref: commit(ref, cwd) for ref in refs}
    if len(heads) != len(refs) or len(set(heads.values())) != len(heads):
        raise ValueError('Refs must be distinct and resolve to distinct commits')
    paths = {}
    for ref, head in heads.items():
        git('merge-base', '--is-ancestor', base, head, cwd=cwd)
        changed = git('diff', '--no-renames', '--name-only', '-z', base, head, '--', cwd=cwd)
        for path in changed.decode('utf-8', 'surrogateescape').split('\0'):
            if path:
                paths.setdefault(path, []).append(ref)
    shared = []
    for path, groups in sorted(paths.items()):
        if len(groups) < 2:
            continue
        edits = {}
        for ref in groups:
            patch = git('--literal-pathspecs', 'diff', '--no-ext-diff', '--no-textconv', '--no-renames',
                        '--unified=0', '--no-color', base, heads[ref], '--', path, cwd=cwd)
            edits[ref] = hunks(patch.decode('utf-8', 'surrogateescape'))
        risks = []
        for left, right in itertools.combinations(groups, 2):
            if not edits[left] or not edits[right]:
                risks.append({'refs': [left, right], 'kind': 'non-text-or-mode-review'})
                continue
            for a, b in itertools.product(edits[left], edits[right]):
                if intersects(a, b) and a != b:
                    risks.append({'refs': [left, right], 'kind': 'overlapping-edit',
                                  'base_offsets': [[a['start'], a['end']], [b['start'], b['end']]]})
        shared.append({'path': path, 'refs': groups, 'risks': risks})
    return {'base': base, 'heads': heads, 'shared_files': shared,
            'requires_line_review': any(item['risks'] for item in shared),
            'integration_tested': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('refs', nargs='+')
    parser.add_argument('--fail-on-overlap', action='store_true')
    args = parser.parse_args()
    try:
        report = audit(args.base, args.refs)
    except (ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'audit failed: {exc}\n')
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return int(args.fail_on_overlap and report['requires_line_review'])


if __name__ == '__main__':
    raise SystemExit(main())
