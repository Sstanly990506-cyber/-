import { test } from 'node:test';
import assert from 'node:assert/strict';
import { testPlan, validateHandoff, probe } from '../tools/engineering_check.mjs';

test('focused leaf and explicit test; shared or unknown changes fall back to full', () => {
  const selected = testPlan(['js/csv.js','tests/csv.test.mjs']);
  assert.equal(selected.mode,'focused');
  assert.equal(selected.commands.length,1);
  assert.match(selected.commands[0],/tests\/csv\.test\.mjs/);
  assert.equal(testPlan(['js/store.js','js/csv.js']).mode,'full');
  assert.equal(testPlan(['.github/workflows/ci.yml']).mode,'full');
  assert.equal(testPlan([]).mode,'full');
  assert.equal(testPlan(['AGENTS.md']).mode,'full');
});
const base = 'a'.repeat(40), head = 'b'.repeat(40);
const report = {tasks:[53],base,head,files:['AGENTS.md'],tests:[{command:'CI',status:'pending',evidence:''}],risks:[],remaining:[]};
const git = args => {
  if (args[0] === 'rev-parse') return head+'\n';
  if (args[0] === 'diff') return 'AGENTS.md\0';
  return '';
};
test('handoff accepts exact git metadata, not an assertion of test success', () => {
  assert.deepEqual(validateHandoff(report,git),[]);
  assert.ok(validateHandoff({...report,files:['other']},git).includes('changed files mismatch'));
  assert.ok(validateHandoff({...report,head:base},git).length);
  assert.ok(validateHandoff({...report,tests:[{command:'CI',status:'passed',evidence:''}]},git).includes('invalid tests'));
  assert.ok(validateHandoff(report,a=>a[0]==='status'?'?? file':git(a)).includes('working tree is not clean'));
});
test('health probe rejects invalid origins and bounds sample count', async () => {
  await assert.rejects(probe('https://user:pass@example.com'));
  await assert.rejects(probe('https://example.com/path'));
  await assert.rejects(probe('https://example.com',11));
});
test('health probe records HTTP failures and bad health without leaking payload', async () => {
  let i=0;
  const request = async (url,options) => {
    assert.equal(url.pathname,'/api/health');
    assert.equal(options.redirect,'error');
    const responses=[new Response('{"ok":true}'),new Response('private',{status:500}),new Response('{"ok":false,"secret":"hidden"}')];
    return responses[i++];
  };
  const result=await probe('http://localhost:4173',3,request);
  assert.equal(result.failures,2);
  assert.equal(result.successRate,1/3);
  assert.equal(result.results[1].status,500);
  assert.equal(result.results[2].error,'invalid_health');
  assert.ok(!JSON.stringify(result).includes('hidden'));
});
test('health probe records timeout and network errors', async () => {
  let i=0;
  const result=await probe('http://localhost',2,async()=>{throw Object.assign(new Error('secret'),{name:i++?'TypeError':'TimeoutError'});});
  assert.equal(result.failures,2);
  assert.deepEqual(result.results.map(r=>r.error),['timeout','request_error']);
  assert.ok(!JSON.stringify(result).includes('secret'));
});
