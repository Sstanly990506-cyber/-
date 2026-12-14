// Generate Git-grounded handoff metadata and compare independent group reports.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { validateHandoff } from './engineering_check.mjs';

const sha = /^[0-9a-f]{40}$/;
const validTasks = tasks => Array.isArray(tasks) && tasks.length > 0 &&
  tasks.every(n => Number.isSafeInteger(n) && n > 0) && new Set(tasks).size === tasks.length;
const validFiles = files => Array.isArray(files) && files.length > 0 &&
  files.every(f => typeof f === 'string' && f.length > 0) && new Set(files).size === files.length;
export function gitRunner(cwd = process.cwd()) {
  return args => execFileSync('git', args, {cwd, encoding:'utf8', stdio:['ignore','pipe','pipe']});
}
export function generateHandoff(base, tasks, git = gitRunner()) {
  if (!sha.test(base) || !validTasks(tasks)) throw new Error('invalid base or task IDs');
  const head = git(['rev-parse','HEAD']).trim();
  git(['merge-base','--is-ancestor',base,head]);
  const files = git(['diff','--no-renames','--name-only','-z',base,head]).split('\0').filter(Boolean).sort();
  const report = {tasks:[...tasks].sort((a,b)=>a-b),base,head,files,
    tests:[{command:'full CI for exact head',status:'pending',evidence:''}],
    risks:['Test results have not been independently verified.'],
    remaining:['Attach test evidence and review remaining acceptance criteria.']};
  const errors = validateHandoff(report,git);
  if (errors.length) throw new Error(errors.join('; '));
  return report;
}
export function auditReports(reports) {
  if (!Array.isArray(reports) || reports.length < 2) throw new Error('at least two handoffs required');
  const tasks = new Map(), paths = new Map(), heads = new Set(), bases = new Set();
  const invalid = [];
  const add = (map,key,index) => map.set(key,[...(map.get(key) ?? []),index]);
  reports.forEach((r,i) => {
    if (!r || !validTasks(r.tasks) || !validFiles(r.files) || !sha.test(r.base ?? '') ||
        !sha.test(r.head ?? '') || r.base === r.head || heads.has(r.head)) {invalid.push(i+1);return;}
    heads.add(r.head); bases.add(r.base);
    r.tasks.forEach(id=>add(tasks,id,i+1));
    r.files.forEach(path=>add(paths,path,i+1));
  });
  const duplicates = map => [...map].filter(([,groups])=>groups.length>1).map(([value,groups])=>({value,groups}));
  const duplicateTasks = duplicates(tasks), overlappingFiles = duplicates(paths);
  return {valid:invalid.length===0 && duplicateTasks.length===0,
    invalidReports:invalid,duplicateTasks,overlappingFiles,
    mixedBases:bases.size>1,requiresReview:overlappingFiles.length>0||bases.size>1,
    gitAndTestsIndependentlyVerified:false};
}
function main([command,...args]) {
  if (command==='generate' && args.length===2 && /^\d+(,\d+)*$/.test(args[1])) {
    console.log(JSON.stringify(generateHandoff(args[0],args[1].split(',').map(Number)),null,2));
  } else if (command==='audit' && args.length>=2) {
    const result=auditReports(args.map(p=>JSON.parse(readFileSync(p,'utf8'))));
    console.log(JSON.stringify(result,null,2));
    if (!result.valid) process.exitCode=1;
  } else throw new Error('Usage: handoff_audit.mjs generate BASE_SHA 49,50 | audit REPORT1.json REPORT2.json ...');
}
if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  try {main(process.argv.slice(2));}
  catch (e) {console.error('Handoff audit failed: '+e.message);process.exitCode=2;}
}
