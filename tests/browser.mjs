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
const suites=[
  ['overview'],['daily'],['review'],['pagination','pagination-ui'],
  ['networking','networking-ui'],['proactive'],['portals','portals-ui'],['resume-pair'],['interviews']
];
const names=process.argv.slice(2);
const selected=names.length?suites.filter(([name])=>names.includes(name)):suites;
if(names.length && selected.length!==names.length)throw new Error('Choose each browser suite by name once');
run('npm',['run','build','--','--outDir',dist]);
for(const [suite,prefix=suite] of selected){
  const previous=new Set(readdirSync(root));
  run(process.execPath,['tests/'+suite+'-browser.mjs',...(suite==='overview'?['--audit']:[])]);
  const output=readdirSync(root).find(d=>d.startsWith(prefix+'-')&&!previous.has(d));
  if(!output||!readdirSync(path.join(root,output)).some(file=>
      file.endsWith('.png')&&statSync(path.join(root,output,file)).size>0))
    throw new Error(suite+' produced no browser captures');
}
console.log(selected.length+' browser suites passed on '+dist);
