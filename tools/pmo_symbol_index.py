"""Read only selected Python symbol locations; emit compact JSON, never source text."""
import argparse
import ast
import json
from pathlib import Path
import subprocess


def symbols(source, query=''):
    result = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if query.casefold() not in node.name.casefold():
                continue
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            result.append({'name': node.name, 'start': first, 'end': node.end_lineno})
    return result


def report(paths, query='', ref=None, root=Path('.')):
    result = []
    root = root.resolve()
    sha = None
    if ref is not None:
        sha = subprocess.check_output(['git', 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}'], cwd=root, text=True).strip()
    for raw in paths:
        path = Path(raw)
        if path.is_absolute() or '..' in path.parts or path.suffix != '.py':
            raise ValueError('expected repository-relative Python path')
        if sha:
            source = subprocess.check_output(['git', 'show', f'{sha}:{path.as_posix()}'], cwd=root).decode('utf-8-sig')
        else:
            file = (root / path).resolve()
            if not file.is_relative_to(root):
                raise ValueError('path outside repository')
            source = file.read_text(encoding='utf-8-sig')
        found = symbols(source, query)
        if found or not query:
            result.append({'path': path.as_posix(), 'lines': len(source.splitlines()), 'symbols': found})
    return {'ref': sha or 'working-tree', 'query': query, 'files': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+')
    parser.add_argument('--symbol', default='')
    parser.add_argument('--ref')
    args = parser.parse_args()
    try:
        data = report(args.paths, args.symbol, args.ref)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f'index failed: {exc}\n')
    print(json.dumps(data, ensure_ascii=True, separators=(',', ':')))
    return 0 if data['files'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
