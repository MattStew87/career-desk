// Live display-only smoke check: no clicks or keyboard events reach the remote browser.
import {chromium,expect} from '@playwright/test';
import {spawn,execFileSync} from 'node:child_process';
import path from 'node:path';
const root=process.cwd(),python=path.join(root,'.venv/bin/python'),port=Number(process.env.LIVE_VIEWER_PORT||18767);
const token=execFileSync(python,['-c',`
import secrets,hashlib
from pathlib import Path
from app.store import Store,now
s=Store(Path('data'));assert s.get('research_browser_mode')=='manual'
t=secrets.token_urlsafe(32);s.execute('INSERT INTO session VALUES(?,?)',(hashlib.sha256(t.encode()).hexdigest(),now()+180));print(t)
`],{encoding:'utf8'}).trim();
const server=process.env.LIVE_VIEWER_PORT?null:spawn(python,['server.py','--port',String(port),'--no-worker','--no-bootstrap'],{stdio:'ignore'});
let browser;
try{
  for(let i=0;i<60;i++){try{if((await fetch(`http://127.0.0.1:${port}/api/health`)).ok)break}catch{}await new Promise(r=>setTimeout(r,100))}
  browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true});
  const context=await browser.newContext();await context.addCookies([{name:'career_session',value:token,url:`http://127.0.0.1:${port}`}]);
  const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(`http://127.0.0.1:${port}/api/research/viewer/`);
  await expect(page.locator('#status')).toContainText('Connected · You control this browser',{timeout:20000});
  await expect(page.locator('#screen canvas')).toBeVisible();
  expect(errors).toEqual([]);
  console.log('Live authenticated viewer connected and rendered the browser; no remote input sent.');
}finally{
  await browser?.close();server?.kill('SIGTERM');
  execFileSync(python,['-c',"import sys,hashlib;from pathlib import Path;from app.store import Store;Store(Path('data')).execute('DELETE FROM session WHERE hash=?',(hashlib.sha256(sys.stdin.read().encode()).hexdigest(),))"],{input:token,stdio:['pipe','ignore','inherit']});
}
