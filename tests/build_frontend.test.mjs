import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, copyFile, readFile, writeFile, rm, access } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';

test('repeat builds fingerprint references and remove deleted assets without modifying source', async t => {
  const root = await mkdtemp(join(tmpdir(), 'sanqing-build-'));
  t.after(() => rm(root, { recursive:true, force:true }));
  for (const dir of ['tools','js','views']) await mkdir(join(root, dir));
  await copyFile(new URL('../tools/build_frontend.mjs', import.meta.url), join(root,'tools/build_frontend.mjs'));
  const source = '<script type="module" src="js/main.js?v=old"></script>';
  await writeFile(join(root,'index.html'), source);
  await writeFile(join(root,'js/main.js'), 'export const main = 1;');
  await writeFile(join(root,'js/obsolete.js'), 'export const obsolete = 1;');
  const build = () => execFileSync(process.execPath, [join(root,'tools/build_frontend.mjs')], {encoding:'utf8'}).match(/\(([0-9a-f]{16})\)/)[1];
  const first = build();
  await access(join(root,'dist/js/obsolete.js'));
  assert.match(await readFile(join(root,'dist/index.html'),'utf8'), new RegExp('main\\.js\\?v=' + first));
  assert.equal(build(), first);
  await rm(join(root,'js/obsolete.js'));
  const second = build();
  assert.notEqual(second, first);
  await assert.rejects(access(join(root,'dist/js/obsolete.js')), {code:'ENOENT'});
  assert.match(await readFile(join(root,'dist/index.html'),'utf8'), new RegExp('main\\.js\\?v=' + second));
  assert.equal(await readFile(join(root,'index.html'),'utf8'), source);
});
