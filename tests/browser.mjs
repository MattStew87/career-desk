// One build and one disposable, loopback-only fixture at a time.
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readdirSync, statSync} from 'node:fs';
import path from 'node:path';

const root=path.resolve('.test-output');
mkdirSync(root,{recursive:true,mode:0o700});
const dist=path.join(mkdtempSync(path.join(root,'verify-')),'dist');
const run=(command,args)=>execFileSync(command,args,{
  stdio:'inherit',env:{...process.env,CAREER_FRONTEND_DIR:dist}
});
run('npm',['run','build','--','--outDir',dist]);
for(const [suite,prefix=suite] of [
  ['overview'],['daily'],['review'],['pagination','pagination-ui'],
  ['networking','networking-ui'],['proactive'],['portals','portals-ui'],['resume-pair']
]){
  const previous=new Set(readdirSync(root));
  run(process.execPath,['tests/'+suite+'-browser.mjs',...(suite==='overview'?['--audit']:[])]);
  const output=readdirSync(root).find(d=>d.startsWith(prefix+'-')&&!previous.has(d));
  if(!output||!readdirSync(path.join(root,output)).some(file=>
      file.endsWith('.png')&&statSync(path.join(root,output,file)).size>0))
    throw new Error(suite+' produced no browser captures');
}
console.log('All eight browser suites passed on '+dist);
