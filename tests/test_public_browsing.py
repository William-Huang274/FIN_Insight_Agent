"""Public release integrity, paging, read continuity and concurrent cold start."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import sqlite3
from threading import Event
from time import sleep

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from apps.workbench.backend.application import public_browsing as browsing
from apps.workbench.backend.api.v1 import data_library as routes
from sec_agent.research_foundation import industry_data
from sec_agent.research_foundation.research_library import open_library


def seal(path, **extra):
    manifest=dict(access_scope='public',version='research_library.v1',sha256=sha256(path.read_bytes()).hexdigest())
    path.with_suffix('.sqlite.manifest.json').write_text(json.dumps({**manifest,**extra}))


@pytest.fixture
def release(tmp_path):
    path=tmp_path/'public.sqlite'
    db=sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE snapshot_metadata(key,value);
    INSERT INTO snapshot_metadata VALUES('state','published_public_library.v1');
    CREATE TABLE company_cards(entity_id,sector,expansion_depth,payload,ticker);
    CREATE TABLE entities(id,name,kind);
    CREATE TABLE sources(id,published_at,vintage,access_state,metadata);
    CREATE TABLE entity_sources(entity_id,source_id);
    CREATE TABLE data_gaps(entity_id,status);
    CREATE TABLE institution_positions(manager_id);
    CREATE TABLE passages(id,source_id,body);
    CREATE TABLE retrieval_chunks(id,parent_id,source_id,ordinal,body);
    INSERT INTO sources VALUES ('s','2024-03-01','dated_original','readable','{}'),
        ('blocked','2024-03-01','dated_original','restricted','{}');
    INSERT INTO entity_sources VALUES ('000','s'),('000','s'),('000','blocked');
    INSERT INTO data_gaps VALUES ('000','available'),('000','missing'),('000','not_applicable');
    INSERT INTO institution_positions VALUES ('000'),('000');
    INSERT INTO passages VALUES ('b','s','first'),('a','s','second'),('z','blocked','closed');
    INSERT INTO retrieval_chunks VALUES ('3','a','s',0,'three'),('2','b','s',1,'two'),
        ('1','b','s',0,'one'),('4','z','blocked',0,'closed');
    """)
    db.executemany("INSERT INTO entities VALUES (?,?, 'company')",[(f'{i:03}',f'name{i:03}') for i in range(415)])
    db.executemany("INSERT INTO company_cards VALUES (?, ?, 1,'{}','')",[(f'{i:03}','b' if i>260 else 'a') for i in range(415)])
    db.commit()
    db.close()
    seal(path)
    return path


def test_directory_crosses_blocks_and_preserves_counts(release):
    browser=browsing.PublicBrowser(release)
    browser.warm()
    assert browser.status()['state']=='ready'
    for query,sector,start,limit in [('', '',0,50),('','',195,100),('','',399,200),
            ('','a',240,21),('NAME0','',0,10),('','',420,1)]:
        assert browser.companies(query,sector,start,limit)==industry_data.companies(
            release,query=query,sector=sector,offset=start,limit=limit)
    row=browser.companies('','',0,1)['items'][0]
    assert (row['source_count'],row['open_gaps'])==(1,1)
    assert industry_data.position_counts(release)=={'000':2}
    row['card']['edited']=True
    assert 'edited' not in browser.companies('','',0,1)['items'][0]['card']


def test_chunk_windows_keep_order_metadata_and_access_checks(release):
    library=open_library(release)
    first=library.read('s','2025-01-01',limit=2)
    assert [r['id'] for r in first['items']]==['1','2']
    assert first['source']['eligible'] and first['next_start']==2
    end=library.read('s','2025-01-01',start=2,limit=2)
    assert end['next_start'] is None and [r['id'] for r in end['items']]==['3']
    assert not library.read('blocked','2025-01-01')['items']
    assert not library.read('s','2023-01-01')['items']
    with pytest.raises(ValueError):library.read('s','2025-01-01',limit=41)
    with sqlite3.connect(release) as db:db.execute('DROP TABLE retrieval_chunks')
    seal(release)
    assert open_library(release).read('s','2025-01-01',limit=1)['items'][0]['id']=='b'


def test_no_stale_results_on_manifest_or_data_replacement(release):
    browser=browsing.PublicBrowser(release)
    assert browser.read('k',lambda p:1)==1
    for change in (dict(access_scope='organization'),dict(sha256='wrong')):
        seal(release,**change)
        with pytest.raises(HTTPException) as exc:browser.read('k',lambda p:2)
        assert exc.value.status_code==503 and browser.status()['state']=='invalid'
    seal(release)
    assert browser.read('k',lambda p:3)==3
    with sqlite3.connect(release) as db:db.execute("UPDATE entities SET name='revised' WHERE id='000'")
    with pytest.raises(HTTPException):browser.read('k',lambda p:4)
    seal(release)
    def replace(path):
        seal(path,extra='replacement')
        return 5
    with pytest.raises(HTTPException) as exc:browser.read('k',replace)
    assert exc.value.status_code==409
    assert browser.read('k',lambda p:6)==6


def test_concurrent_requests_share_work_and_do_not_cache_failure(release,monkeypatch):
    real=browsing.open_library
    calls=[]
    def opening(path):
        calls.append('verify')
        sleep(.02)
        return real(path)
    monkeypatch.setattr(browsing,'open_library',opening)
    browser=browsing.PublicBrowser(release,max_bytes=32)
    def work(path):
        calls.append('read')
        sleep(.04)
        return [1]
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(lambda _:browser.read('k',work),range(8)))==[[1]]*8
    assert calls==['verify','read']
    with pytest.raises(KeyError):browser.read('other',lambda _:{}['missing'])
    assert browser.read('other',lambda _:42)==42
    browser.read('large',lambda _:'x'*64)
    assert browser.read('large',lambda _:'new')=='new'
    assert browser.size<=32


def test_auth_precedes_cache_and_lifespan_does_not_block_login(release,monkeypatch):
    entered,finish=Event(),Event()
    original=browsing.open_library
    def pause(path):
        entered.set()
        assert finish.wait(8)
        return original(path)
    monkeypatch.setattr(browsing,'open_library',pause)
    def owner(request):
        if not request.headers.get('x-test-owner'):raise HTTPException(401)
        return 'fixture'
    monkeypatch.setattr(routes,'current_owner',owner)
    app=FastAPI()
    app.include_router(routes.build_data_library_router(release.parent,research_library=release))
    with TestClient(app) as client:
        h={'x-test-owner':'yes'}
        try:
            assert entered.wait(3)
            assert client.get('/data-library/status',headers=h).json()['state']=='validating'
        finally:finish.set()
        assert client.get('/data-library/companies',headers=h).json()['total']==415
        assert client.get('/data-library/status',headers=h).json()['state']=='ready'
        assert client.get('/data-library/status').status_code==401
        assert client.get('/data-library/companies').status_code==401
        url='/data-library/companies?view=picker&limit=200&offset=195'
        assert client.get(url).status_code==401
        result=client.get(url,headers=h)
        data=result.json()
        full=client.get(url.replace('picker','full'),headers=h).json()
        assert result.headers['cache-control']=='private, no-store'
        assert data['next_offset']==395 and data['total']==415
        assert len(result.content)<len(client.get(url.replace('picker','full'),headers=h).content)
        assert data['items']==[
            dict(entity_id=r['entity_id'],name=r['name'],ticker=r['ticker'],
                 profile=dict(type=r['profile']['type'],roles=r['profile']['roles']))
            for r in full['items']]
        assert 'card' in full['items'][0] and 'source_count' in full['items'][0]

def test_statement_projection_reuses_verified_pages_without_collapsing_revisions(release,monkeypatch):
    from apps.workbench.backend.application import statement_grid
    monkeypatch.setenv('FINSIGHT_STATEMENT_RELEASE',str(release.parent/'unused.json'))
    with sqlite3.connect(release) as db:
        db.executescript("""
          CREATE TABLE financial_points(id TEXT,entity_id TEXT,taxonomy TEXT,concept TEXT,
          label TEXT,value TEXT,unit TEXT,period_start TEXT,period_end TEXT,filed_at TEXT,
          fiscal_year INTEGER,fiscal_period TEXT,form TEXT,accession TEXT,source_id TEXT,payload TEXT);
          CREATE TABLE filing_catalog(entity_id TEXT,accession TEXT,filed_at TEXT,period_end TEXT);
          INSERT INTO filing_catalog VALUES('000','file','2025-08-01','2025-06-30');
        """)
        db.executemany("""INSERT INTO financial_points VALUES(?,'000','us-gaap',
          'NetCashProvidedByUsedInOperatingActivities','Operating cash',?,'USD',
          '2024-07-01','2025-06-30','2025-08-01',2025,'Q2','10-Q','file','s',
          '{"context_id":"TTM","locator":"row_1","source_sha256":"abc","unused":"large"}')""",
          [(str(i),str(i+10)) for i in range(902)])
    seal(release)
    calls=[]
    original=statement_grid.page
    def read(*args):
        calls.append(args)
        return original(*args)
    def owner(request):
        if not request.headers.get('x-test-owner'):raise HTTPException(401)
        return 'fixture'
    monkeypatch.setattr(routes,'current_owner',owner)
    monkeypatch.setattr(statement_grid,'page',read)
    app=FastAPI()
    app.include_router(routes.build_data_library_router(release.parent,research_library=release))
    h={'x-test-owner':'yes'}
    base='/data-library/companies/000/data?kind=financial&account=cashflow&limit=900'
    url=base+'&view=statement'
    with TestClient(app) as client:
        res=client.get(url,headers=h)
        assert res.status_code==200,res.text[:120]
        page=res.json()
        assert page['total']==902 and page['next_offset']==900
        assert 'no-store' in res.headers['cache-control']
        first=page['items'][0]
        assert first['value']=='10' and first['context_id']=='TTM' and first['locator']=='row_1'
        assert first['source_id']=='s' and first['report_end']=='2025-06-30'
        assert first['source_sha256']=='abc' and 'payload' not in first
        assert client.get(url,headers=h).content==res.content and len(calls)==1
        assert client.get(url).status_code==401
        last=client.get(url+'&offset=900',headers=h).json()
        assert len({r['id'] for r in page['items']+last['items']})==902
        assert client.get(url+'&as_of=2025-07-31',headers=h).json()['total']==0
        assert client.get(base,headers=h).status_code==422
        assert client.get(url+'&query=invalid',headers=h).status_code==422
        assert client.get(url.replace('financial','prices'),headers=h).status_code==422
        assert client.get(url.replace('limit=900','limit=901'),headers=h).status_code==422
        monkeypatch.setattr(statement_grid.statement_database,'release_key',lambda:'revision-two')
        assert client.get(url,headers=h).status_code==200 and len(calls)==4
        release.write_bytes(b'invalid')
        assert client.get(url,headers=h).status_code==503
