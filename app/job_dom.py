"""Read the selected posting header without depending on generated CSS classes."""
CARD_JS=r'''(expected={}) => {
 const norm=value=>(value||'').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
 const visible=e=>e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
 const leaf=e=>![...e.children].some(child=>norm(child.innerText)===norm(e.innerText));
 const tab=document.title.replace(/^\(\d+\)\s*/,'').split('|').map(v=>v.trim());
 const oldTitle=document.querySelector('.job-details-jobs-unified-top-card__job-title,.jobs-unified-top-card__job-title,.top-card-layout__title');
 const oldCompany=document.querySelector('.job-details-jobs-unified-top-card__company-name,.jobs-unified-top-card__company-name,.topcard__org-name-link');
 const title=expected.title||oldTitle?.innerText?.trim()||(tab.length===3&&tab[2]==='LinkedIn'?tab[0]:'');
 const company=expected.company||oldCompany?.innerText?.trim()||(tab.length===3&&tab[2]==='LinkedIn'?tab[1]:'');
 if(!title||!company)return null;
 const nodes=[...document.querySelectorAll('h1,h2,h3,[role=heading],p,span,a,button')].filter(e=>visible(e)&&leaf(e));
 const titleNode=nodes.find(e=>norm(e.innerText)===norm(title));
 if(!titleNode)return null;
 let root=titleNode;
 for(let depth=0;root&&depth<12;depth++,root=root.parentElement){
   if(['HTML','BODY','MAIN'].includes(root.tagName)||root.getAttribute('role')==='main'||root.querySelector('aside'))return null;
   const text=root.innerText||'';
   if(text.length>10000||/^\s*About the job\s*$/im.test(text))return null;
   if(!nodes.some(e=>root.contains(e)&&norm(e.innerText)===norm(company)))continue;
   const actions=[...root.querySelectorAll('a,button')].filter(e=>visible(e)&&/^(apply|easy apply|apply now|apply on company website)$/i.test(e.innerText.trim()));
   const closed=/\b(?:no longer|not currently) accepting applications\b/i.test(text);
   if(!actions.length&&!closed)continue;
   const lines=text.split(/\n/).map(v=>v.trim()).filter(Boolean),at=lines.findIndex(v=>norm(v)===norm(title));
   const oldLocation=root.querySelector('.job-details-jobs-unified-top-card__primary-description-container,.jobs-unified-top-card__bullet,.topcard__flavor--bullet');
   const location=(oldLocation?.innerText||lines[at+1]||'').split(/[·•]/).filter(part=>!/(?:applicants?|applications?|promoted|reposted|posted|ago|clicked apply)/i.test(part)).map(v=>v.trim()).filter(Boolean).join(' · ');
   const arrangement=nodes.filter(e=>root.contains(e)&&norm(e.innerText)!==norm(company)&&norm(e.innerText)!==norm(title)).map(e=>e.innerText.trim()).find(value=>/^(on[- ]site|hybrid|remote)$/i.test(value))||'';
   return {root,title,company,location,arrangement,closed,buttons:actions.map(e=>e.innerText.trim()),text:text.slice(0,6000)};
 }
 return null;
}'''
SNAPSHOT_JS='expected=>{const value=('+CARD_JS+')(expected);if(!value)return null;const {root,...data}=value;return data}'
