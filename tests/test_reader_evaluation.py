import json
import sqlite3
import pytest
from tools.reader_evaluation import inventory,evaluate
from app import generated_readers as gr


def database(tmp_path):
 path=tmp_path/'history.sqlite3'
 with sqlite3.connect(path) as con:
  con.execute('CREATE TABLE setting(key TEXT PRIMARY KEY,value TEXT)')
  rows={'reader_attempt:one':{'company':'Example','board':'https://example.test/careers','state':'unavailable'},
        'reader_attempt:bad':[],
        'company_board_checks':{'example':{'state':'needs_adapter','checked_urls':['https://example.test/']},
          'Second':{'state':'needs_adapter','checked_urls':['https://second.test/jobs/one','https://second.test/','https://second.test/careers']}}}
  con.executemany('INSERT INTO setting VALUES(?,?)',[(k,json.dumps(v)) for k,v in rows.items()])
 return path


def test_inventory_deduplicates_history_and_prefers_explicit_stored_board(tmp_path):
 path=database(tmp_path);before=path.read_bytes()
 rows,counts=inventory(path,True)
 assert rows==[('Example','https://example.test/careers'),('Second','https://second.test/careers')]
 assert counts['unique_history_companies']==2 and counts['overlap_companies']==1
 assert counts['invalid_history_rows']==1
 assert path.read_bytes()==before


@pytest.mark.asyncio
async def test_public_evaluation_validates_runtime_without_live_writes(tmp_path,monkeypatch):
 path=database(tmp_path);before=path.read_bytes();calls=[]
 async def build(company,url):
  calls.append((company,url));program=gr.propose(url,'<a href="/jobs/one">Data Engineer</a><a href="/jobs/two">Software Engineer</a>')
  program['tests']={'checks':['two_job_details','employer_match','repeat_read','cross_host_isolation'],'sample_urls':['https://example.test/jobs/one','https://example.test/jobs/two']}
  return program
 async def fetch(source):assert source['validation_limit']==2;return [{},{}]
 monkeypatch.setattr(gr,'build',build);monkeypatch.setattr(gr,'fetch_jobs',fetch)
 summary=await evaluate(path,tmp_path/'output',2,True,2)
 assert summary['validated']==2 and summary['source_changes']==0
 assert len(calls)==2 and path.read_bytes()==before


@pytest.mark.asyncio
async def test_native_feed_plan_requires_two_distinct_complete_employer_jobs(monkeypatch):
 from tools.reader_evaluation import official_feed
 from app import company_boards,discovery
 async def candidates(store,raw,company,attempted,**kwargs):
  assert store is None and kwargs['hints']==['https://example.test/careers']
  return {('ashby','example'):{'kind':'ashby','locator':'example','name':'Example'}},[],set(),False
 jobs=[{'title':'Data Engineer','company':'Example','description':'Published duties. '*20,'location':'Boston, MA','url':'https://jobs.ashbyhq.com/example/'+str(i)} for i in range(2)]
 async def fetch(source):assert source['validation_limit']==2;return jobs
 monkeypatch.setattr(company_boards,'candidates_for',candidates);monkeypatch.setattr(discovery,'fetch_source',fetch)
 assert (await official_feed('Example','https://example.test/careers'))['complete_jobs']==2
 jobs[1]['location']=''
 assert await official_feed('Example','https://example.test/careers') is None
 jobs[1]['location']='Boston, MA';jobs[1]['url']=jobs[0]['url']
 assert await official_feed('Example','https://example.test/careers') is None


@pytest.mark.asyncio
async def test_verification_blocker_does_not_attempt_alternate_access(tmp_path,monkeypatch):
 from tools import reader_evaluation
 path=database(tmp_path)
 async def blocked(*args):raise ValueError('Public page blocked by verification')
 async def unused(*args):raise AssertionError('Do not try alternate access after verification')
 monkeypatch.setattr(gr,'build',blocked);monkeypatch.setattr(reader_evaluation,'official_feed',unused)
 result=await evaluate(path,tmp_path/'blocked',1,False,1,True)
 assert result['validated']==0 and result['checked']==1
