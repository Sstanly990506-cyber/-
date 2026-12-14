// Package the public application without sharing the server's source or data.
import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { dirname, posix } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));

async function filesIn(directory, extension) {
  const entries = await readdir(root + directory, { withFileTypes: true });
  const files = await Promise.all(entries.map(entry => {
    const path = posix.join(directory, entry.name);
    if (entry.isDirectory() && directory) return filesIn(path, extension);
    return entry.isFile() && entry.name.endsWith(extension) ? path : [];
  }));
  return files.flat();
}

const paths = ['index.html', ...await filesIn('', '.css'), ...await filesIn('js', '.js'),
  ...await filesIn('views', '.html')].sort();
const sources = new Map(await Promise.all(paths.map(async path => [path, await readFile(root + path, 'utf8')])));
const hash = createHash('sha256');
hash.update(await readFile(new URL(import.meta.url)));
for (const [path, contents] of sources) hash.update(path + '\0' + contents + '\0');
const version = hash.digest('hex').slice(0, 16);

// dist is exclusively generated output. Clear it after reading all source files
// so renamed or deleted assets cannot survive a subsequent build.
await rm(root + 'dist', { recursive: true, force: true });

for (const [path, source] of sources) {
  const contents = source
    .replace(/(const (?:APP_ASSET_VERSION|APP_BUILD) = ')[^']+(')/g, `$1${version}$2`)
    .replace(/(['"])((?:\.\.?\/|\/)?[a-z0-9_.\/-]+\.(?:js|css|html))(?:\?v=[a-z0-9_.-]+)?\1/gi,
      (original, quote, reference) => {
        const resolved = reference.startsWith('/') ? reference.slice(1) : posix.join(dirname(path), reference);
        if (!sources.has(resolved)) return original;
        return `${quote}${reference}?v=${version}${quote}`;
      });
  const target = root + 'dist/' + path;
  await mkdir(dirname(target), { recursive: true });
  await writeFile(target, contents, 'utf8');
}
console.log(`Built ${paths.length} public assets (${version})`);
