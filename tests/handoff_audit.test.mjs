import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,writeFileSync,renameSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createServer} from 'node:http';
import {generateHandoff,auditReports,gitRunner} from '../tools/handoff_audit.mjs';
import {validateHandoff,probe} from '../tools/engineering_check.mjs';

test('actual Git handoff includes both rename paths and rejects dirty state',()=>{
  const dir=mkdtempSync(join(tmpdir(),'sq-handoff-'));
  try {
    const git=gitRunner(dir);
    git(['init','-q']);git(['config','user.email','fixture@example.invalid']);git(['config','user.name','Fixture']);
    writeFileSync(join(dir,'before.txt'),'fixture');
    git(['add','.']);git(['commit','-qm','base']);
    const base=git(['rev-parse','HEAD']).trim();
    renameSync(join(dir,'before.txt'),join(dir,'after.txt'));
    git(['add','-A']);git(['commit','-qm','rename']);
    const report=generateHandoff(base,[57,55],git);
    assert.deepEqual(report.tasks,[55,57]);
    assert.deepEqual(report.files,['after.txt','before.txt']);
    assert.equal(report.tests[0].status,'pending');
    assert.deepEqual(validateHandoff(report,git),[]);
    writeFileSync(join(dir,'dirty.txt'),'fixture');
    assert.throws(()=>generateHandoff(base,[55],git),/working tree is not clean/);
  } finally {rmSync(dir,{recursive:true,force:true});}
});
const base='a'.repeat(40);
const make=(head,tasks,files)=>({base,head:head.repeat(40),tasks,files});
test('independent reports detect duplicate task claims and shared file review',()=>{
  const a=make('b',[49,50],['api/routes.py']);
  const b=make('c',[51,52],['api/routes.py','tests/example.py']);
  const review=auditReports([a,b]);
  assert.equal(review.valid,true);
  assert.equal(review.requiresReview,true);
  assert.deepEqual(review.overlappingFiles,[{value:'api/routes.py',groups:[1,2]}]);
  assert.equal(review.gitAndTestsIndependentlyVerified,false);
  const duplicate=auditReports([a,{...b,tasks:[50,51]}]);
  assert.equal(duplicate.valid,false);
  assert.deepEqual(duplicate.duplicateTasks,[{value:50,groups:[1,2]}]);
  assert.equal(auditReports([a,a]).valid,false);
  assert.equal(auditReports([a,{...b,base:'d'.repeat(40)}]).mixedBases,true);
});
test('actual loopback health probe measures a successful and failed HTTP response',async()=>{
  let calls=0;
  const server=createServer((req,res)=>{
    assert.equal(req.url,'/api/health');
    const ok=++calls===1;
    res.writeHead(ok?200:503,{'content-type':'application/json'});
    res.end(JSON.stringify({ok}));
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try {
    const result=await probe('http://127.0.0.1:'+server.address().port,2);
    assert.equal(result.successRate,.5);
    assert.equal(result.failures,1);
    assert.deepEqual(result.results.map(x=>x.status),[200,503]);
  } finally {server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});
