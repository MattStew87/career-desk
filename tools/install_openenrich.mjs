import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';

const revision='570042c8b5db008aeb9026e4c2cfbd7f90712b82';
const dest=fileURLToPath(new URL('../.venv/openenrich/',import.meta.url));
const temp=mkdtempSync(join(tmpdir(),'openenrich-'));
function git(...args){
  return execFileSync('git',args,{cwd:temp,encoding:'utf8',timeout:45000});
}
try{
  git('init','--quiet');
  git('fetch','--quiet','--no-tags','--depth=1','https://github.com/openenrich/openenrich.git',revision);
  const read=path=>git('show',revision+':'+path);
  for(const name of ['core/normalize','core/domains','providers/patterns','providers/scrape']){
    const path=join(dest,name+'.js');
    mkdirSync(dirname(path),{recursive:true});
    const {outputText}=ts.transpileModule(read('src/'+name+'.ts'),{
      compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}
    });
    writeFileSync(path,outputText);
  }
  writeFileSync(join(dest,'LICENSE'),read('LICENSE'));
  writeFileSync(join(dest,'package.json'),JSON.stringify({type:'module',private:true,revision}));
  console.log('Installed OpenEnrich site reader at '+revision);
}finally{
  rmSync(temp,{recursive:true,force:true});
}
