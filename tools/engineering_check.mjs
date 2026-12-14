// Development-only helpers. Never deploy, mutate databases, or execute selected tests.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const full = [
  'python -m compileall api api_server.py tests',
  'python -m unittest discover -s tests -v',
  'node --experimental-vm-modules --test tests/*.mjs',
  'node tools/build_frontend.mjs',
  'Run existing CI Chromium and WebKit browser jobs before merge',
];
const leaf = new Map([
  ['js/money.js', ['tests/finance_fixes.test.mjs', 'tests/monthly_statement.test.mjs']],
  ['js/csv.js', ['tests/csv.test.mjs']],
  ['js/theme.js', ['tests/theme.test.mjs']],
  ['api/pricing.py', ['tests/test_pricing.py', 'tests/order_machine_price.test.mjs']],
  ['tools/engineering_check.mjs', ['tests/engineering_check.test.mjs']],
]);
export function testPlan(paths) {
  const selected = new Set();
  for (const path of paths) {
    if (leaf.has(path)) for (const test of leaf.get(path)) selected.add(test);
    else if (/^tests\/test_[a-z0-9_]+\.py$/.test(path) || /^tests\/[a-z0-9_]+\.test\.mjs$/.test(path) || path === 'tests/test_transport.mjs') selected.add(path);
    else if (/^docs\/[A-Za-z0-9_.-]+\.md$/.test(path) || path === 'AGENTS.md') continue;
    else return { mode: 'full', commands: full, milestone: 'full CI required' };
  }
  if (!selected.size) return { mode: 'full', commands: full, milestone: 'full CI required' };
  const commands = [...selected].sort().map(p => p.endsWith('.py')
    ? 'python -m unittest discover -s tests -p ' + p.split('/').pop() + ' -v'
    : 'node --experimental-vm-modules --test ' + p);
  return { mode: 'focused', commands, milestone: 'full CI required' };
}
const sha = /^[0-9a-f]{40}$/;
function stringList(value) {
  return Array.isArray(value) && value.every(s => typeof s === 'string' && s.trim().length);
}
export function validateHandoff(report, git) {
  const errors = [];
  if (!report || typeof report !== 'object' || Array.isArray(report)) return ['report must be an object'];
  if (!Array.isArray(report.tasks) || !report.tasks.length || !report.tasks.every(n => Number.isInteger(n) && n > 0) || new Set(report.tasks).size !== report.tasks.length) errors.push('invalid task IDs');
  if (!sha.test(report.base ?? '') || !sha.test(report.head ?? '') || report.base === report.head) errors.push('invalid base/head SHA');
  if (!stringList(report.files) || !report.files.length || new Set(report.files).size !== report.files.length) errors.push('invalid files');
  if (!Array.isArray(report.tests) || !report.tests.length || !report.tests.every(t => t && typeof t.command === 'string' && t.command.trim() && ['passed','failed','pending','blocked'].includes(t.status) && typeof t.evidence === 'string' && (t.status !== 'passed' || t.evidence.trim()))) errors.push('invalid tests');
  if (!stringList(report.risks) || !stringList(report.remaining)) errors.push('invalid risks/remaining');
  if (errors.length) return errors;
  try {
    if (git(['rev-parse','HEAD']).trim() !== report.head) errors.push('HEAD mismatch');
    git(['merge-base','--is-ancestor',report.base,report.head]);
    const actual = git(['diff','--no-renames','--name-only','-z',report.base,report.head]).split('\0').filter(Boolean).sort();
    if (JSON.stringify(actual) !== JSON.stringify([...report.files].sort())) errors.push('changed files mismatch');
    if (git(['status','--porcelain','--untracked-files=normal']).trim()) errors.push('working tree is not clean');
  } catch { errors.push('Git verification failed'); }
  return errors;
}
export async function probe(origin, samples = 3, request = fetch) {
  const url = new URL(origin);
  if (!['http:','https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('provide an HTTP(S) origin without credentials or path');
  if (!Number.isInteger(samples) || samples < 1 || samples > 10) throw new Error('samples must be 1–10');
  const results = [];
  for (let i = 0; i < samples; i++) {
    const start = performance.now();
    let status = null, ok = false, error = null;
    try {
      const response = await request(new URL('/api/health', url), {redirect:'error', signal:AbortSignal.timeout(5000), headers:{Accept:'application/json'}});
      status = response.status;
      if (response.ok) {
        const body = await response.json();
        ok = body?.ok === true;
        if (!ok) error = 'invalid_health';
      } else { error = 'http_error'; await response.body?.cancel(); }
    } catch (e) { error = e?.name === 'TimeoutError' || e?.name === 'AbortError' ? 'timeout' : 'request_error'; }
    results.push({status, ok, error, latencyMs:Math.round(performance.now()-start)});
  }
  const times = results.map(r=>r.latencyMs).sort((a,b)=>a-b);
  const failures = results.filter(r=>!r.ok).length;
  return {samples, failures, successRate:(samples-failures)/samples, p95Ms:times[Math.ceil(samples*.95)-1], results};
}
async function main(args) {
  const [command, ...rest] = args;
  if (command === 'plan') console.log(JSON.stringify(testPlan(rest), null, 2));
  else if (command === 'verify' && rest.length === 1) {
    const report = JSON.parse(readFileSync(rest[0],'utf8'));
    const errors = validateHandoff(report, a=>execFileSync('git',a,{encoding:'utf8',stdio:['ignore','pipe','pipe']}));
    console.log(JSON.stringify({valid:!errors.length, errors, testsVerified:false},null,2));
    if (errors.length) process.exitCode = 1;
  } else if (command === 'probe' && (rest.length === 1 || rest.length === 3 && rest[1] === '--samples')) {
    const result = await probe(rest[0], rest.length === 3 ? Number(rest[2]) : 3);
    console.log(JSON.stringify(result,null,2));
    if (result.failures) process.exitCode = 1;
  } else { console.error('Usage: engineering_check.mjs plan [paths...] | verify REPORT.json | probe ORIGIN [--samples N]'); process.exitCode = 2; }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch(() => { console.error('Engineering check failed; verify inputs and local environment.'); process.exitCode = 2; });
}
