import json
from app import regional_boards as rb


def test_hatchpad_keeps_real_employer_and_requirements():
 html='''<h1 class="entry-title">Data Engineer</h1><div class="job-page-quick-hits"><h2>Example</h2></div><p class="job-title-mobile">📍 Hybrid 🏢 Washington, DC</p><div class="et_pb_text_inner">Job Description '''+'Build pipelines. '*20+'''</div><div class="et_pb_text_inner">Requirements: active clearance required.</div><a href="https://jobs.lever.co/hatchit/abc/apply">Apply now</a>'''
 j=rb.parse('https://www.myhatchpad.com/job/example',html)
 assert j['company']=='Example' and 'Washington' in j['location']
 assert 'active clearance' in j['description'] and j['external_key']=='lever:abc'


def test_builtin_keeps_dc_when_not_first_office_and_no_invented_apply_url():
 n={'@type':'JobPosting','title':'Data Engineer','hiringOrganization':{'name':'Example'},'description':'Build data services. '*20,'jobLocation':[{'address':{'addressLocality':'Boston'}},{'address':{'addressLocality':'Washington','addressRegion':'DC'}}]}
 html='<script type="application/ld+json">'+json.dumps({'@graph':[n]})+'</script>'
 j=rb.parse('https://builtin.com/job/example/123',html)
 assert 'Washington, DC' in j['location'] and j['apply_url']==j['url']
 html+='<template><a href="/job/example/123?handler=ApplyRedirect">Apply</a></template>'
 assert 'ApplyRedirect' in rb.parse(j['url'],html)['apply_url']


def test_listing_ignores_mail_and_other_hosts():
 html='<a href="mailto:info@example.org">Email</a><a href="https://evil.example/job/x">Software Engineer</a><a href="/job/example">Software Engineer</a>'
 assert rb.links('https://builtin.com/jobs/washington-dc',html)==['https://builtin.com/job/example']
