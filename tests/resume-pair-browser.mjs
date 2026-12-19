import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';

const root=process.cwd(),port=18772,url=`http://127.0.0.1:${port}`;
const directory=path.join(root,'.test-output',`resume-pair-${Date.now()}`);
await mkdir(directory,{recursive:true});
execFileSync(path.join(root,'.venv/bin/python'),['-B','-c',`
from pathlib import Path
from docx import Document
import sys
from app.store import Store
from app.documents import add_document,create_pdf
from app.resume_policy import configure
s=Store(Path(sys.argv[1])/'data');s.set('profile',{'email':'candidate@example.com'})
ids=[]
for name in ['Resume','Resume_v2']:
    p=Path(sys.argv[1])/(name+'.docx')
    d=Document();d.add_paragraph('Candidate');d.add_paragraph('candidate@example.com');d.add_paragraph('Built tools and data pipelines.');d.save(p)
    source=add_document(s,p.name,p.read_bytes());pdf=create_pdf(s,source['id']);ids.append(pdf['id'])
    (Path(sys.argv[1])/(name+'.pdf')).write_bytes((s.root/pdf['path']).read_bytes())
configure(s,*ids)
`,directory]);
const server=spawn(path.join(root,'.venv/bin/python'),['-B','-c',`
from pathlib import Path
import sys,uvicorn
from app.api import create_app
uvicorn.run(create_app(Path(sys.argv[1])/'data',run_worker=False,bootstrap=False),host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','pipe','pipe']});
let output='',browser;
server.stderr.on('data',b=>{output=(output+b).slice(-5000)});
try{
  let ready=false;
  for(let i=0;i<60;i++){try{if((await fetch(url+'/api/health')).ok){ready=true;break}}catch{}await new Promise(r=>setTimeout(r,200))}
  if(!ready)throw Error(output);
  browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  await context.request.post(url+'/api/auth/register',{data:{password:'resume-browser-password'}});
  const page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(url+'/#settings/resume');
  await expect(page.getByRole('heading',{name:'Active files',exact:true})).toBeVisible();
  await expect(page.locator('[data-resume-slot]')).toHaveCount(2);
  await expect(page.locator('[data-resume-slot="ai"]')).toContainText('Resume.pdf');
  await expect(page.locator('[data-resume-slot="general"]')).toContainText('Resume_v2.pdf');
  await expect(page.getByText('Role versions',{exact:true})).toHaveCount(0);
  const link=await page.locator('[data-resume-slot="ai"] a').getAttribute('href');
  const response=await context.request.get(url+link);
  if(!response.ok()||!response.headers()['content-type'].includes('application/pdf'))throw Error('PDF preview unavailable');
  const before=await (await context.request.get(url+'/api/state')).json();
  if('resume_families' in before || 'tailor_resume' in before.profile)throw Error('Retired configuration is still exposed');
  await page.goto(url+'/#settings/preferences');
  await expect(page.getByRole('heading',{name:'Job preferences',exact:true})).toBeVisible();
  await expect(page.getByText('Automatically refine résumé wording',{exact:true})).toHaveCount(0);
  await page.goto(url+'/#settings/resume');
  await page.getByLabel('Replace Applied AI PDF',{exact:true}).setInputFiles({name:'Updated AI.pdf',mimeType:'application/pdf',buffer:await response.body()});
  await expect(page.locator('[data-resume-slot="ai"]')).toContainText('Updated AI.pdf');
  const after=await (await context.request.get(url+'/api/state')).json();
  if(after.resume_pair.general!==before.resume_pair.general||after.documents.length!==2)throw Error('Replacement affected the other slot');
  await page.screenshot({path:path.join(directory,'desktop.png'),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.reload();
  await expect(page.getByRole('heading',{name:'Active files',exact:true})).toBeVisible();
  await expect.poll(()=>page.locator('.sidebar').evaluate(e=>e.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
  await expect.poll(()=>page.locator('.settings-panel').evaluate(e=>e.getBoundingClientRect().right)).toBeLessThanOrEqual(390);
  await expect(page.getByLabel('Replace Data and software engineering PDF',{exact:true})).toBeAttached();
  if(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2))throw Error('Mobile overflow');
  await page.screenshot({path:path.join(directory,'mobile.png'),fullPage:true});
  if(errors.length)throw Error(errors.join('\n'));
  console.log('Résumé pair: two slots, PDF preview, replacement, history and responsive layout passed. '+directory);
}finally{if(browser)await browser.close();server.kill('SIGTERM');}
