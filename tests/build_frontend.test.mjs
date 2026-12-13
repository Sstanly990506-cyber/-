import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, mkdir, copyFile, writeFile, readFile, rm, access } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

test('rebuild removes obsolete assets and preserves current sources', async () => {
  const root = await mkdtemp(join(tmpdir(), 'sanqing-build-'));
  try {
    for (const dir of ['tools', 'js', 'views']) await mkdir(join(root, dir));
    await copyFile(new URL('../tools/build_frontend.mjs', import.meta.url), join(root, 'tools/build_frontend.mjs'));
    const put = (name, value) => writeFile(join(root, name), value);
    const build = () => execFileSync(process.execPath, [join(root, 'tools/build_frontend.mjs')], { cwd: root });
    const index = '<script src="js/current.js"></script>';
    await put('index.html', index);
    await put('js/current.js', 'export const current = true;');
    await put('js/obsolete.js', 'export const obsolete = true;');
    await put('views/obsolete.html', '<p>old</p>');
    await put('styles.css', 'body {}');
    build();
    await access(join(root, 'dist/js/obsolete.js'));
    await access(join(root, 'dist/views/obsolete.html'));
    await rm(join(root, 'js/obsolete.js'));
    await rm(join(root, 'views/obsolete.html'));
    build();
    for (const old of ['js/obsolete.js', 'views/obsolete.html']) {
      await assert.rejects(access(join(root, 'dist', old)), { code: 'ENOENT' });
    }
    assert.match(await readFile(join(root, 'dist/index.html'), 'utf8'), /js\/current\.js\?v=[a-f0-9]{16}/);
    assert.equal(await readFile(join(root, 'dist/js/current.js'), 'utf8'), 'export const current = true;');
    assert.equal(await readFile(join(root, 'index.html'), 'utf8'), index);
    assert.equal(await readFile(join(root, 'dist/styles.css'), 'utf8'), 'body {}');
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
