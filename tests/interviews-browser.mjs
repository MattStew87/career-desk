import {fixturePort,waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';
const root=process.cwd(),port=await fixturePort(),url='http://127.0.0.1:'+port;
const directory=path.join(root,'.test-output','interviews-'+Date.now());
await mkdir(directory,{recursive:true});
execFileSync(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys
from app.store import Store
s=Store(Path(sys.argv[1]))
s.set('preferences',{'paused':True,'provider':'codex_only'})
for status in ('interview','applied','assessment','offer'):
 s.upsert_job({'title':'Example '+status+' role','company':'Example Company','status':status})
`,directory]);
const server=spawn(path.join(root,'.venv/bin/python'),['-c',`
from pathlib import Path
import sys,uvicorn
from app.api import create_app
app=create_app(Path(sys.argv[1]),run_worker=False,bootstrap=False)
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{cwd:root,stdio:['ignore','pipe','pipe']});
let browser,output='';
server.stderr.on('data',chunk=>output=(output+chunk).slice(-3000));
try{
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 await page.goto(url);
 await page.getByLabel('Dashboard password',{exact:true}).fill('interviews-fixture-password');
 await page.getByLabel('Confirm password',{exact:true}).fill('interviews-fixture-password');
 await page.getByRole('button',{name:'Create workspace'}).click();
 await page.getByRole('link',{name:'Interviews',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Interviews',exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:/Example interview role/}).locator('.badge')).toHaveText('Needs scheduling');
 const interviewFilter=page.getByRole('group',{name:'Application groups'}).locator('[data-status=interviews]');
 await expect(interviewFilter).toHaveAttribute('aria-pressed','true');
 expect(await interviewFilter.evaluate(el=>getComputedStyle(el).backgroundColor)).not.toBe('rgba(0, 0, 0, 0)');
 await page.getByRole('button',{name:/Example interview role/}).click();
 const modal=page.getByRole('dialog');
 await expect(modal.getByLabel('Interview stage')).toHaveValue('needs_scheduling');
 await page.route('**/api/jobs/*/interview',route=>route.fulfill({status:503,json:{detail:'Could not save interview stage'}}));
 await modal.getByLabel('Interview stage').selectOption('scheduled');
 await expect(modal.getByRole('alert')).toContainText('Could not save interview stage');
 await expect(modal.getByLabel('Interview stage')).toHaveValue('needs_scheduling');
 await page.unroute('**/api/jobs/*/interview');
 await modal.getByLabel('Interview stage').selectOption('scheduled');
 await expect(modal.getByLabel('Interview stage')).toHaveValue('scheduled');
 await modal.getByRole('button',{name:'Messages',exact:true}).click();
 await expect(modal.getByLabel('Interview stage')).toHaveCount(0);
 await modal.getByRole('button',{name:'Details',exact:true}).click();
 await expect(modal.getByLabel('Interview stage')).toHaveValue('scheduled');
 await page.screenshot({path:path.join(directory,'interview-detail.png'),animations:'disabled'});
 await modal.getByRole('button',{name:'Close',exact:true}).click();
 await page.reload();
 await expect(page.getByRole('button',{name:/Example interview role/}).locator('.badge')).toHaveText('Scheduled');
 await page.getByRole('group',{name:'Interview stages'}).getByRole('button',{name:'Needs scheduling',exact:true}).click();
 await expect(page.getByRole('button',{name:/Example interview role/})).toHaveCount(0);
 await page.getByRole('group',{name:'Interview stages'}).getByRole('button',{name:'Scheduled',exact:true}).click();
 await page.getByRole('button',{name:/Example interview role/}).click();
 await modal.getByLabel('Interview stage').selectOption('awaiting_outcome');
 await expect(modal.getByLabel('Interview stage')).toHaveValue('awaiting_outcome');
 await modal.getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('group',{name:'Interview stages'}).getByRole('button',{name:'Awaiting outcome',exact:true}).click();
 await expect(page.getByRole('button',{name:/Example interview role/})).toBeVisible();
 await expect(page.getByRole('button',{name:/Example interview role/}).locator('.badge')).toHaveText('Awaiting outcome');
 await page.screenshot({path:path.join(directory,'interviews-desktop.png'),animations:'disabled'});
 await page.getByRole('button',{name:'Applied',exact:false}).filter({has:page.locator('strong')}).click();
 for(const status of ['applied','assessment','offer'])await expect(page.getByRole('button',{name:new RegExp('Example '+status+' role')})).toBeVisible();
 await expect(page.getByRole('button',{name:/Example interview role/})).toHaveCount(0);
 await page.setViewportSize({width:390,height:844});
 await page.getByRole('button',{name:'Toggle navigation'}).click();
 await page.getByRole('link',{name:'Interviews',exact:true}).click();
 await expect(page.getByRole('heading',{name:'Interviews',exact:true})).toBeVisible();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.screenshot({path:path.join(directory,'interviews-mobile.png'),animations:'disabled'});
 console.log('Interview browser checks passed. Artifacts: '+directory);
}catch(error){console.error(output);throw error}finally{await browser?.close();server.kill('SIGTERM')}
