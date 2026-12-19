// Read one contact over stdin. Career Desk controls all network access.
import {createInterface} from 'node:readline';
import {DomainMemory} from '../.venv/openenrich/core/domains.js';
import {normalizeRow} from '../.venv/openenrich/core/normalize.js';
import {scrapeDomain} from '../.venv/openenrich/providers/scrape.js';
import {inferPattern} from '../.venv/openenrich/providers/patterns.js';

const input=createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]();
const receive=async()=>JSON.parse((await input.next()).value);
const send=value=>process.stdout.write(JSON.stringify(value)+'\n');
const row=normalizeRow(await receive());
const pages=[];
async function fetchText(url){
  send({url});
  const html=await receive();
  if(html&&!url.endsWith('/robots.txt'))pages.push({url,html});
  return html;
}
async function match(){
  if(!row?.first||!row.last)return null;
  const {emails}=await scrapeDomain(row.domain,new DomainMemory(),{fetchText,maxPages:4});
  const matches=[];
  for(const email of emails){
    const pattern=inferPattern(email,row.first,row.last);
    if(!pattern||pattern==='first'||pattern==='last')continue;
    const full=['first.last','firstlast','first_last','first-last','last.first'].includes(pattern);
    for(const {url,html} of pages){
      const text=html.toLowerCase().replace(/%40/g,'@');
      const at=text.indexOf(email);
      if(at<0)continue;
      if(!full&&!text.slice(Math.max(0,at-180),at+email.length+180).includes(row.fullName.toLowerCase()))continue;
      matches.push({address:email,url});
      break;
    }
  }
  return matches.length===1?matches[0]:null;
}
send({result:await match()});
