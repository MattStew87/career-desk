import {fixturePort, waitForDashboard} from './fixture.mjs';
import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import path from 'node:path';

const directory=path.resolve('.test-output','review-'+Date.now()),port=await fixturePort(),url='http://127.0.0.1:'+port;
await mkdir(directory,{recursive:true});
const server=spawn('.venv/bin/python',['-c',`
import sys,uvicorn
from pathlib import Path
from app import api
sys.path.insert(0,'tests')
from test_review_selection import flagged_roles
app=api.create_app(Path(sys.argv[1]),bootstrap=False,run_worker=False)
api.readiness=lambda _: []
roles=flagged_roles(app.state.store)
job=app.state.store.job(roles[0])
app.state.store.update_job(roles[0],fit={**job['fit'],'eligibility':[{
    'kind':'essential','status':'unknown','requirement':'Spreadsheet modeling','reason':'The supporting evidence for this particular skill was inconclusive.'
}]})
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]))
`,directory,String(port)],{stdio:['ignore','ignore','inherit']});
let browser;
try{
 await waitForDashboard(server,port);
 browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 const button=name=>page.getByRole('button',{name,exact:true});
 await page.goto(url+'/#applications/review');
 for(const label of ['Dashboard password','Confirm password'])await page.getByLabel(label,{exact:true}).fill('review-test-password');
 await button('Create workspace').click();
 const example=page.locator('.review-entry').filter({hasText:'Example 0'});
 await expect(example.locator('p')).toHaveCount(0);
 await expect(example).not.toContainText('Spreadsheet modeling');
 await example.locator('.job-row').hover();
 expect(await example.evaluate(e=>getComputedStyle(e).backgroundColor)).not.toBe('rgba(0, 0, 0, 0)');
 await example.locator('.job-row').click();
 await expect(page.locator('.review-flags li').first()).toHaveText('Spreadsheet modeling — no clear evidence');
 await page.locator('.review-flags summary').click();
 await expect(page.locator('.review-flags p')).toContainText('The supporting evidence for this particular skill was inconclusive.');
 await page.setViewportSize({width:390,height:844});
 const flags=page.locator('.review-flags');
 await flags.locator('summary').click();
 await expect(flags.locator('p')).toBeHidden();
 await flags.locator('summary').click();
 await expect(flags.locator('p')).toBeVisible();
 expect(await flags.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
 await page.screenshot({path:path.join(directory,'flags-mobile.png')});
 await page.setViewportSize({width:1440,height:1000});
 await page.screenshot({path:path.join(directory,'flags.png')});
 await button('Close').click();
 const all=button('Select all on page');
 await all.click();
 await expect(button('Approve 3 & start')).toBeEnabled();
 const search=page.getByLabel('Search applications');
 await search.fill('Example 1');
 await expect(page.getByRole('checkbox')).toHaveCount(1);
 await expect(button('Approve & start')).toBeDisabled();
 await search.fill('');
 await expect(page.getByRole('checkbox')).toHaveCount(3);
 await all.click();
 await page.getByRole('checkbox',{name:'Select AI Engineer at Example 0'}).uncheck();
 for(const width of [1440,390]){
   await page.setViewportSize({width,height:960});
   if(width===390)await expect.poll(()=>page.locator('aside').first().evaluate(el=>el.getBoundingClientRect().right)).toBeLessThanOrEqual(0);
   await expect(button('Approve 2 & start')).toBeEnabled();
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
   await page.screenshot({path:path.join(directory,'review-'+width+'.png'),fullPage:true});
 }
 await button('Approve 2 & start').click();
 await expect(page.getByText('Selected applications started')).toBeVisible();
 const batch=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()).then(s=>s.batch));
 expect(batch.items.map(j=>j.company).sort()).toEqual(['Example 0','Example 1','Example 2']);
 expect(batch.items.filter(j=>j.stage==='review').map(j=>j.company)).toEqual(['Example 0']);
 const running=items=>page.evaluate(async items=>{
   const jobs=await Promise.all(items.map(j=>fetch('/api/jobs/'+j.id).then(r=>r.json())));
   return jobs.filter(j=>j.in_batch).map(j=>j.company).sort();
 },items);
 expect(await running(batch.items)).toEqual(['Example 1','Example 2']);
 await expect(page.getByRole('checkbox')).toHaveCount(1);
 await page.getByRole('checkbox',{name:'Select AI Engineer at Example 0'}).check();
 await button('Approve & add 1').click();
 await expect(page.getByText('Added to the running batch')).toBeVisible();
 const extended=await page.evaluate(()=>fetch('/api/state?scope=today').then(r=>r.json()).then(s=>s.batch));
 expect(extended.id).toBe(batch.id);
 expect(extended.selected).toBe(3);
 expect(await running(extended.items)).toEqual(['Example 0','Example 1','Example 2']);
 expect(errors).toEqual([]);
 console.log('Review selection passed',directory);
}finally{await browser?.close();server.kill('SIGTERM')}
