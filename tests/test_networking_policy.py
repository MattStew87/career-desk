import json
from unittest.mock import AsyncMock
from types import SimpleNamespace
import pytest
from app.store import Store
from app import experience_policy as e,networking as n,networking_score as ns

@pytest.mark.parametrize('text,skip',[
 ('You have 1.5+ years of experience as a software engineer.',False),
 ('Required: 6+ years of software engineering experience.',True),
 ('Required: 2–12+ years of industry software engineering experience.',False),
 ('Required: 3-4 years of relevant work experience.',False),
 ('Required: five years of production experience.',True),
 ('Minimum 6-year experience working as Support Engineer.',True),
 ('5+ years in IT engineering, ideally at a cloud-native company.',True),
 ('Have 5+ years across infrastructure engineering, ideally at SaaS scale.',True),
 ('Proficient in Go, ideally with 5+ years building production services.',False),
 ('Minimum 5+ years of experience shipping architectures preferred',False),
 ('Preferred qualifications\n5+ years of software experience.\nRequirements\n4+ years running production databases.',True),
 ('Preferred qualifications\n5+ years of software experience.',False),
 ('Required: 4+ years of SQL analytics experience.',False),
 ('Required: 5+ years of SQL analytics experience.',True),
 ('Required: 4+ years of data engineering with production ETL and dbt.',True),
 ('We have processed 200,000 years of audio.',False),
 ('4+ years of experience or a relevant masters degree.',False),
])
def test_required_years(text,skip):
 assert bool(e.exclusion({'description':text})) is skip

def make_job(s):
 jid,_=s.upsert_job({'company':'Example','title':'Data Engineer','status':'matched'})
 s.update_job(jid,fit={'decision':'match','score':90});return jid

def test_low_networking_score_releases_only_networking_hold(tmp_path):
 s=Store(tmp_path);s.set('networking_installed',True);jid=make_job(s)
 n.ensure(s,jid)
 s.execute("UPDATE networking_job SET state='held' WHERE job_id=?",(jid,))
 s.task('networking','Conversation','Hold',jid);s.task('browser','Needs answer','Question',jid)
 s.update_job(jid,fit={'decision':'match','score':92,'networking':{'score':65,'reason':'Weak overlap','essential_gap':False}})
 assert n.ensure(s,jid)
 assert s.one('SELECT state FROM networking_job')['state']=='released'
 assert s.one("SELECT state FROM task WHERE kind='networking'")['state']=='done'
 assert s.one("SELECT state FROM task WHERE kind='browser'")['state']=='open'
 assert s.job(jid)['submission_state']=='none'
 n.ensure(s,jid)
 assert len(s.rows("SELECT * FROM event WHERE kind='networking_score_release'"))==1
 with pytest.raises(ValueError,match='qualifying networking score'):n.retry(s,jid)
 assert n.ensure(s,jid)

def test_missing_score_waits_and_high_score_researches(tmp_path):
 s=Store(tmp_path);s.set('networking_installed',True);s.set('networking_score_policy_v1',True);jid=make_job(s)
 assert not n.ensure(s,jid)
 assert s.one("SELECT kind FROM run WHERE state='queued'")['kind']=='network_score'
 assert not s.rows('SELECT * FROM research_run')
 s.update_job(jid,fit={'decision':'match','score':85,'networking':{'score':86,'essential_gap':False}})
 assert not n.ensure(s,jid)
 assert s.one('SELECT state FROM research_run')['state']=='queued'

def test_essential_gap_cannot_qualify_for_automatic_outreach():
 value={'interest':50,'experience':35,'company':15,'essential_gap':False,'reason':'Strong'}
 assert ns.normalize(value,{})['score']==100
 result=ns.normalize(value,{'eligibility':[{'kind':'essential','status':'unknown'}]})
 assert result['score']==79 and result['essential_gap']

def test_skip_closes_review_without_submitting(tmp_path):
 s=Store(tmp_path);jid=make_job(s);s.update_job(jid,status='review');s.task('review','Review','Overqualified',jid);s.enqueue('evaluate',jid)
 assert e.skip(s,s.job(jid),'Requires six years')
 assert s.job(jid)['status']=='skipped' and s.job(jid)['submission_state']=='none'
 assert s.one('SELECT state FROM task')['state']=='done'
 assert s.one('SELECT state FROM run')['state']=='cancelled'

@pytest.mark.parametrize('score,expected',[(85,'held'),(57,'released')])
def test_legacy_hold_waits_for_score_and_preserves_contact(tmp_path,score,expected):
 s=Store(tmp_path);s.set('networking_installed',True);jid=make_job(s)
 n.ensure(s,jid)
 pid,_=n.add_person(s,{'name':'Existing contact','url':'https://example.com/contact'},job_id=jid)
 n.hold_for_contact(s,jid)
 s.set('networking_score_policy_v1',True)
 assert not n.ensure(s,jid)
 assert s.one('SELECT state FROM networking_job')['state']=='pending'
 assert not s.one("SELECT id FROM task WHERE kind='networking' AND state='open'")
 n.hold_for_contact(s,jid)
 assert s.one('SELECT state FROM networking_job')['state']=='pending'
 s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':score,'essential_gap':False}})
 n.ensure(s,jid)
 assert s.one('SELECT state FROM networking_job')['state']==expected
 assert s.one('SELECT id FROM person')['id']==pid
 assert bool(s.one("SELECT id FROM task WHERE kind='networking' AND state='open'"))==(expected=='held')

def test_late_research_result_cannot_hold_low_scoring_job(tmp_path):
 s=Store(tmp_path);s.set('networking_installed',True);jid=make_job(s);n.ensure(s,jid)
 run=s.one('SELECT * FROM research_run')
 s.update_job(jid,fit={'decision':'match','score':95,'networking_override':True,'networking':{'score':50}})
 assert n.complete(s,run,[{'name':'Contact','url':'https://example.com/contact'}])==0
 assert s.one('SELECT state FROM networking_job')['state']=='released'
