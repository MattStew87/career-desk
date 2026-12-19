import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),directory=path.join(root,'.test-output','portals-ui-'+Date.now()),port=18777;
await mkdir(directory,{recursive:true});
const server=spawn(path.join(root,'.venv/bin/python'),['-B','-c',`
import sys,uvicorn
from pathlib import Path
from app.api import create_app
from app import networking as n,portals
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
s=app.state.store;s.set('networking_installed',True)
for company,score in [('LowCo',50),('HighCo',85)]:
 jid,_=s.upsert_job({'company':company,'title':'AI Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':score}})
 n.ensure(s,jid);n.add_person(s,{'name':company+' Contact','url':'https://example.org/'+company},job_id=jid);n.hold_for_contact(s,jid)
s.upsert_job({'company':'Portal employer','title':'Applied role','status':'applied','submission_state':'confirmed','source':'greenhouse:fixture'})
portals.schedule(s)
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','ignore','pipe']});
let stderr='',browser;server.stderr.on('data',d=>stderr+=d);
try{
 for(let i=0;i<80;i++){try{if((await fetch(`http://127.0.0.1:${port}/api/health`)).ok)break}catch{}await new Promise(r=>setTimeout(r,100))}
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(`http://127.0.0.1:${port}`);await page.getByLabel('Dashboard password').fill('portals-test-password');await page.getByLabel('Confirm password').fill('portals-test-password');await page.getByRole('button',{name:'Create workspace'}).click();
 await page.getByRole('link',{name:'Applications',exact:true}).click();
 await page.locator('.job-row').filter({hasText:'LowCo'}).click();
 await expect(page.getByRole('dialog')).toBeVisible();await expect(page.getByRole('link',{name:'View job contacts'})).toHaveCount(0);await expect(page.locator('.networking-job')).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.locator('.job-row').filter({hasText:'HighCo'}).click();await expect(page.getByRole('link',{name:'View job contacts'})).toBeVisible();await page.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('button',{name:'Employer portals',exact:true}).click();
 const modal=page.getByRole('dialog',{name:'Employer portals'});await expect(modal.getByRole('heading',{name:'Saved portals'})).toBeVisible();await expect(modal.getByText('MyGreenhouse',{exact:true})).toBeVisible();await expect(modal.getByRole('link',{name:'Open',exact:true})).toHaveAttribute('href','https://my.greenhouse.com');await expect(modal.getByText('Not checked yet')).toBeVisible();
 await modal.getByRole('button',{name:'Checked',exact:true}).click();await expect(modal.getByText('Check due',{exact:true})).toHaveCount(0);
 await modal.getByRole('button',{name:'Add portal',exact:true}).click();await modal.getByLabel('Employer',{exact:true}).fill('Acme');await modal.getByLabel('Candidate portal URL').fill('https://acme.example/candidate');await modal.getByRole('button',{name:'Add portal',exact:true}).click();await expect(modal.getByText('Acme',{exact:true})).toBeVisible();
 for(const width of [1440,390]){await page.setViewportSize({width,height:1000});await page.screenshot({path:path.join(directory,`portals-${width}.png`),fullPage:true});expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)}
 await modal.getByRole('button',{name:'Remove Acme portal'}).click();await expect(modal.getByText('Acme',{exact:true})).toHaveCount(0);
 await page.getByRole('button',{name:'Close',exact:true}).click();await expect(modal).toHaveCount(0);
 expect(errors).toEqual([]);console.log(JSON.stringify({result:'passed',directory,checks:['low-score contact controls hidden','qualified contact link','portal check and add/remove','mobile layout','modal close']}));
}catch(e){console.error(stderr.slice(-1500));throw e}finally{await browser?.close();server.kill('SIGTERM')}
