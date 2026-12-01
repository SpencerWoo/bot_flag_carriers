import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import vm from 'node:vm';
const flag = true;
const source = readFileSync(new URL(flag ? '../src/master-git.ts' : '../bot-arena/round.mjs', import.meta.url), 'utf8');
const start = source.indexOf(flag ? 'export function publishTree(' : 'function publish(');
assert.ok(start >= 0);
let body = source.slice(start, source.indexOf('\n}\n', start) + 2)
  .replace('export function publishTree(p: Publication)', 'function publishTree(p)')
  .replace('catch (error: any)', 'catch (error)')
  .replaceAll('import.meta.url', "'file:///fixture/master-git.ts'");
function fixture(fail = false, missingToken = false) {
  const calls = [];
  const env = {BOTMASTER_TASK_ID:'T-fixture', BOTMASTER_COORD_REPO:'/fixture', BOTMASTER_PYTHON:'python3'};
  if (!missingToken) env.BOTMASTER_CLAIM_TOKEN = 'fixture-owner';
  const expected = 'a'.repeat(40), commit = 'c'.repeat(40), tree = 'b'.repeat(40);
  const config = {source_branch:flag ? 'main' : 'codex/bot-arena', remote:'origin'};
  const context = {
    process:{env,execPath:'node'}, Error, JSON, URL,
    fs:{readFileSync:()=>JSON.stringify(config)},
    readFileSync:()=>JSON.stringify(config),
    path:{join:(...xs)=>xs.join('/')}, join:(...xs)=>xs.join('/'),
    checkout:()=>'/native', branchName:()=>config.source_branch, remoteName:()=>config.remote,
    assertCurrent:()=>{},
    git:(...args)=>{
      const xs=flag ? args[0] : args.slice(1);
      if(xs[0]==='push') throw Error('unguarded native push reached');
      if(xs[0]==='rev-parse') return xs[1].endsWith('^{tree}') ? tree : expected;
      return '';
    },
    execFileSync:(command,args)=>{calls.push({command,args});if(fail)throw Error('ownership rejected');return '';},
    spawnSync:(command,args)=>{calls.push({command,args});return {status:fail?1:0,stderr:fail?'ownership rejected':''};}
  };
  vm.runInNewContext(body + (flag ? ';this.invoke=publishTree;' : ';this.invoke=publish;'),context);
  return {calls,run:()=>flag ? context.invoke({branch:config.source_branch,expectedHead:expected,commit,tree,id:'qualification-fixture'}) : context.invoke('/native','origin','refs/heads/'+config.source_branch,expected,commit)};
}
test('native coordinated publication delegates to the repository-owned guarded publisher',()=>{
  const f=fixture();f.run();
  assert.equal(f.calls.length,1);
  assert.ok(f.calls[0].args.includes('publish-prepared'));
  assert.ok(f.calls[0].args.includes('--expected-source'));
  assert.ok(f.calls[0].args.includes('--object-repo'));
});
test('rejected ownership never falls back to an unguarded native push',()=>{
  const f=fixture(true);assert.throws(f.run,/ownership rejected/);
  assert.equal(f.calls.length,1);
});
test('incomplete ownership cannot publish',()=>{
  const f=fixture(false,true);assert.throws(f.run,/Incomplete repository task ownership/);
  assert.equal(f.calls.length,0);
});
