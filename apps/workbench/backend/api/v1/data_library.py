"""Public document coverage and parameterized, read-only financial data browsing."""
from contextlib import asynccontextmanager, closing
from pathlib import Path
import sqlite3
import json

from fastapi import APIRouter, HTTPException, Query, Request, Response
from ...authentication import current_owner
from ...application.public_browsing import PublicBrowser
from sec_agent.research_foundation.public_library import library_nodes, document_catalog

from sec_agent.research_foundation.financial_library import FinancialQuery, financial_page
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class MetricWorkspaceQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    entity_ids: list[str] = Field(min_length=1,max_length=12)
    section: Literal['overview','catalog','history','valuation','compare','card'] = 'overview'
    metric: str = Field(default='',max_length=200)
    record_id: str = Field(default='',max_length=200)
    as_of: str = '9999-12-31'
    fiscal_year: int | None = None
    period_kind: str = ''
    date_start: str = ''
    date_end: str = ''
    frequency: Literal['native','week_end','month_end'] = 'native'
    alignment: Literal['date','fiscal'] = 'date'
    offset: int = Field(default=0,ge=0)
    limit: int = Field(default=100,ge=1,le=2000)


def build_data_library_router(attachments_root, fact_mart=None, research_library=None):
    browser = PublicBrowser(research_library or Path(attachments_root)/'public-library'/'research-library.sqlite')

    @asynccontextmanager
    async def lifespan(app):
        browser.start()
        yield

    router = APIRouter(prefix='/data-library', lifespan=lifespan)

    @router.get('/status')
    def library_status(request: Request):
        from fastapi.responses import JSONResponse
        current_owner(request)
        return JSONResponse(browser.status(), headers={'Cache-Control':'no-store'})

    @router.post('/metrics/query')
    def metric_workspace(request:Request,query:MetricWorkspaceQuery):
        current_owner(request)
        from sec_agent.research_foundation.metric_workspace import query_metrics
        try:
            if query.section == 'card' and len(query.entity_ids) == 1:
                path = foundation()
                from sec_agent.research_foundation.project_source_captures import metric_capture_snapshot
                from sec_agent.research_foundation.financial_library import content_digest
                snapshot, result = metric_capture_snapshot(path, entity_id=query.entity_ids[0],
                    record_id=query.record_id, as_of=query.as_of)
                result['capture_selection'] = {'kind':'metric','entity_id':query.entity_ids[0],
                    'record_id':query.record_id,'as_of':query.as_of,'snapshot':content_digest(snapshot)}
                return result
            return browser.read(('metrics',query.model_dump_json()),
                lambda current:query_metrics(current,**query.model_dump()))
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    def foundation():
        return browser.verified()[0]

    @router.get('/companies')
    def company_catalog(request: Request, query: str = Query('', max_length=200),
                        sector: str = Query('', max_length=100), offset: int = Query(0, ge=0),
                        limit: int = Query(100, ge=1, le=200), view: Literal['full','picker'] = 'full'):
        current_owner(request)
        if view == 'picker':
            return Response(browser.choices(query, sector, offset, limit), media_type='application/json',
                            headers={'Cache-Control': 'private, no-store'})
        return browser.companies(query,sector,offset,limit)

    @router.get('/companies/{entity_id}')
    def company_card(request:Request,entity_id:str):
        current_owner(request)
        try:return browser.card(entity_id)
        except KeyError:raise HTTPException(404,'未找到这家公司') from None

    @router.get('/companies/{entity_id}/data')
    def company_data(request:Request,entity_id:str,kind:str=Query('financial',pattern='^(financial|prices|positions|holders|filings|derived|disclosures|relationships)$'),query:str=Query('',max_length=200),offset:int=Query(0,ge=0),limit:int=Query(30,ge=1,le=900),group:str=Query('',pattern='^(|operating|offering|compensation|macro|other)$'),account:str=Query('',max_length=100),fiscal_year:int|None=Query(None,ge=1900,le=2200),fiscal_period:str=Query('',pattern='^(|FY|Q1|Q2|Q3|Q4|H1|M9|instant|other|unknown)$'),derived_view:str=Query('latest',pattern='^(latest|history)$'),date_start:str=Query('',max_length=10),date_end:str=Query('',max_length=10),as_of:str=Query('9999-12-31',pattern=r'^\d{4}-\d{2}-\d{2}$'),view:Literal['detail','statement']='detail'):
        current_owner(request)
        from sec_agent.research_foundation.industry_data import data_page
        if view == 'statement':
            if (kind != 'financial' or account not in {'cashflow', 'income', 'balance'} or
                    query or group or fiscal_year is not None or fiscal_period or
                    derived_view != 'latest' or date_start or date_end):
                raise HTTPException(422, '表格视图只支持单张财报，其他筛选请使用明细视图')
            from ...application.statement_grid import grid_response
            return grid_response(browser, entity_id, account, offset, limit, as_of)
        try:return data_page(foundation(),entity_id,kind=kind,query=query,offset=offset,limit=limit,group=group,account=account,fiscal_year=fiscal_year,fiscal_period=fiscal_period,derived_view=derived_view,date_start=date_start,date_end=date_end,as_of=as_of)
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @router.get('/entity-coverage')
    def entity_coverage(request: Request):
        from ...application.statement_rows import coverage
        current_owner(request)
        return browser.read(('entity-coverage',), coverage)

    @router.get('/companies/{entity_id}/cash-flows')
    def statement_rows(request: Request, entity_id: str, offset: int = Query(0, ge=0)):
        from ...application.statement_rows import cash_flows
        current_owner(request)
        try:
            from fastapi import Response
            content = browser.read(('cash-flows', entity_id, offset),
                                   lambda path: cash_flows(path, entity_id, offset), encoded=True)
            return Response(content, media_type='application/json', headers={'Cache-Control': 'private, no-store'})
        except ValueError as exc:
            raise HTTPException(422, '原表未通过校验') from exc

    @router.get('/companies/{entity_id}/network')
    def company_network(request:Request,entity_id:str,depth:int=Query(1,ge=1,le=2)):
        current_owner(request)
        from sec_agent.research_foundation.research_library import open_library
        library=open_library(foundation())
        # UI category filtering happens after readback. Give it a larger bounded
        # window than model context so holder rows cannot hide business links.
        result=library.graph_search(entity_id,'9999-12-31',depth=depth,max_edges=1000)
        ids={entity_id}|{e[k] for e in result['edges'] for k in ('subject','object')}
        result['nodes']=[e for e in library.entities() if e['id'] in ids]
        return result

    @router.get('/research-sources/{document_id}')
    def research_source(request:Request,document_id:str,offset:int=Query(0,ge=0),limit:int=Query(5,ge=1,le=20),passage_id:str|None=Query(None,max_length=200)):
        current_owner(request)
        from sec_agent.research_foundation.research_library import open_library
        library=open_library(foundation())
        if library.has_retrieval_chunks:
            result=library.read(document_id,'9999-12-31',start=offset,limit=limit)
            if passage_id:
                child=library._query('SELECT c.parent_id,c.ordinal,p.rowid AS parent_order FROM retrieval_chunks c JOIN passages p ON p.id=c.parent_id WHERE c.id=? AND c.source_id=?',(passage_id,document_id))
                if child:
                    offset=library._query('SELECT count(*) AS n FROM retrieval_chunks c JOIN passages p ON p.id=c.parent_id WHERE c.source_id=? AND (p.rowid<? OR (c.parent_id=? AND c.ordinal<?))',
                        (document_id,child[0]['parent_order'],child[0]['parent_id'],child[0]['ordinal']))[0]['n']
                    result=library.read(document_id,'9999-12-31',start=offset,limit=limit)
                else:
                    parent=library._query('SELECT * FROM passages WHERE id=? AND source_id=?',(passage_id,document_id))
                    if not parent:raise HTTPException(404,'这条依据不属于所选原文')
                    result.update(items=parent if result['status']=='readable' else [],next_start=None,total=len(parent),offset=0,selected_parent=True)
            if 'total' not in result:
                result.update(total=library._query('SELECT count(*) AS n FROM retrieval_chunks WHERE source_id=?',(document_id,))[0]['n'],offset=offset)
            if result.get('source') and isinstance(result['source'].get('metadata'),str):result['source']['metadata']=json.loads(result['source']['metadata'])
            return result
        if passage_id:
            anchor=library._query('SELECT rowid FROM passages WHERE id=? AND source_id=?',(passage_id,document_id))
            if not anchor:raise HTTPException(404,'这条依据不属于所选原文')
            offset=library._query('SELECT count(*) AS n FROM passages WHERE source_id=? AND rowid<?',(document_id,anchor[0]['rowid']))[0]['n']
        result=library.read(document_id,'9999-12-31',start=offset,limit=limit)
        result['offset']=offset
        if result.get('source') and isinstance(result['source'].get('metadata'),str):
            result['source']['metadata']=json.loads(result['source']['metadata'])
        result['total']=library._query('SELECT count(*) AS n FROM passages WHERE source_id=?',(document_id,))[0]['n']
        return result

    @router.get('/research-sources/{document_id}/original')
    def original_document(request: Request, document_id: str):
        import hashlib, zlib, sqlite3
        from contextlib import closing
        from fastapi.responses import Response
        from sec_agent.research_foundation.research_library import open_library
        current_owner(request)
        path=Path(foundation())
        source=open_library(path).read(document_id,'9999-12-31',start=0,limit=1)
        if source.get('status')!='readable':
            raise HTTPException(404,'原件不可读')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='raw_captures'").fetchone():
                raise HTTPException(404,'当前版本只保存了摘录')
            row=db.execute("SELECT content_type,digest,body_zlib FROM raw_captures WHERE url=? AND status=200",(source['source']['url'],)).fetchone()
        if not row:
            raise HTTPException(404,'当前版本只保存了摘录')
        mime=row[0].split(';')[0].lower()
        raw=zlib.decompress(row[2])
        if hashlib.sha256(raw).hexdigest()!=row[1]:
            raise HTTPException(409,'原件校验未通过')
        if raw.startswith(b'%PDF-'): mime='application/pdf'
        if mime not in ('text/html','application/xhtml+xml','application/pdf'):
            raise HTTPException(415,'此原件使用结构化阅读')
        return Response(raw,media_type=mime,headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'"})

    @router.get('/research-sources/{document_id}/matches')
    def source_matches(request: Request, document_id: str, query: str = Query(min_length=1, max_length=100),
                       offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=50)):
        current_owner(request)
        from sec_agent.research_foundation.research_library import open_library
        library = open_library(foundation())
        if library.read(document_id, '9999-12-31', start=0, limit=1)['status'] != 'readable':
            raise HTTPException(404, '当前资料没有可检索的公开原文')
        # Number rows before filtering, in exactly the order used by library.read.
        # Return anchors only. The existing reader still controls access to text.
        ordered = (
            'SELECT c.id,c.body,row_number() OVER (ORDER BY p.rowid,c.ordinal)-1 AS pos '
            'FROM retrieval_chunks c JOIN passages p ON p.id=c.parent_id WHERE c.source_id=?'
            if library.has_retrieval_chunks else
            'SELECT id,body,row_number() OVER (ORDER BY rowid)-1 AS pos FROM passages WHERE source_id=?'
        )
        rows = library._query(
            'SELECT id,pos FROM (' + ordered + ') WHERE instr(lower(body),lower(?))>0 ORDER BY pos LIMIT ? OFFSET ?',
            (document_id,query,limit+1,offset))
        return {'items':rows[:limit], 'next_offset':offset+limit if len(rows)>limit else None}

    @router.get('/research-sources/{document_id}/presentation')
    def research_source_presentation(request:Request,document_id:str,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100)):
        current_owner(request)
        from sec_agent.research_foundation.industry_data import connect
        from sec_agent.research_foundation.material_presentation import material_view
        from sec_agent.research_foundation.research_library import open_library
        path=foundation()
        result=open_library(path).read(document_id,'9999-12-31',limit=1)
        if result['status']!='readable':raise HTTPException(404,'当前来源没有可读材料')
        with closing(connect(path)) as db:
            try:return material_view(db,result['source'],offset=offset,limit=limit) or {'kind':'text'}
            except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @router.get('/market-prices')
    def market_prices(request: Request, ticker: str = Query('',max_length=30),
                      as_of: str = Query('9999-12-31',pattern=r'^\d{4}-\d{2}-\d{2}$'),
                      limit: int = Query(30,ge=1,le=100)):
        current_owner(request)
        path = Path(attachments_root)/'public-library'/'market-prices.sqlite'
        if not path.is_file(): raise HTTPException(503,'行情数据库尚未接入')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            items=[dict(r) for r in db.execute(
                'SELECT * FROM market_prices WHERE trade_date<=? AND (?=\'\' OR ticker=?) ORDER BY trade_date DESC LIMIT ?',
                (as_of,ticker.upper(),ticker.upper(),limit))]
        return {'items':items,'notice':'行情供应商日线观察，原价与复权收盘价分列；抓取时间不代表历史可获得时点，非发行人财务事实或盈利预测。'}

    @router.get('/sources')
    def sources(request: Request, ticker: str = '', query: str = Query('',max_length=200),
                year: str = '', kind: str = '', as_of: str = Query('9999-12-31',pattern=r'^\d{4}-\d{2}-\d{2}$'),
                offset: int = Query(0,ge=0), limit: int = Query(24,ge=1,le=100)):
        current_owner(request)
        rows, digest = library_nodes(attachments_root, as_of)
        docs = document_catalog(rows)
        filtered = [d for d in docs if (not ticker or d['ticker'] == ticker.upper())
                    and (not year or str(d.get('period_end') or d.get('fiscal_period') or '').startswith(year))
                    and (not kind or d['source_role'] == kind)
                    and (not query or query.casefold() in ' '.join(str(d.get(k) or '') for k in ('ticker','company','title','fiscal_period')).casefold())]
        return {'items': filtered[offset:offset+limit], 'total': len(filtered), 'snapshot':digest,
                'tickers':sorted({str(d['ticker']) for d in docs if d['ticker']}),
                'years':sorted({str(d.get('period_end') or d.get('fiscal_period') or '')[:4] for d in docs if str(d.get('period_end') or d.get('fiscal_period') or '')[:4].isdigit()},reverse=True),
                'kinds':sorted({str(d['source_role']) for d in docs if d['source_role']}),
                'notice':'公共原文可检索，不等于已核验事实；当前目录来自已保存快照。年份筛选为报告期结束年份。'}

    @router.get('/sources/{document_id}')
    def document(request: Request, document_id: str, offset: int = Query(0,ge=0), limit: int = Query(5,ge=1,le=20)):
        current_owner(request)
        rows, digest = library_nodes(attachments_root)
        selected = [r for r in rows if r['parent_document_id'] == document_id and r['node_kind'] == 'section']
        if not selected: raise HTTPException(404, '目录中没有这份公共资料')
        # Full sections, rendered as text/Markdown by the client, never raw HTML.
        return {'sections':[{'title':' / '.join(r.get('section_path') or []), 'text':r.get('content',''), 'selection_id':r['node_id']} for r in selected[offset:offset+limit]],
                'total':len(selected),'snapshot':digest, 'document':next(d for d in document_catalog(rows) if d['document_id']==document_id)}

    @router.get('/financials')
    def financials(request: Request, ticker: str = Query('',max_length=30), query: str = Query('',max_length=200),
                   fiscal_year: int | None = None, period: str = Query('',max_length=30), metric: str = Query('',max_length=100),
                   as_of: str = Query('9999-12-31',pattern=r'^\d{4}-\d{2}-\d{2}$'),
                   offset: int = Query(0,ge=0), limit: int = Query(30,ge=1,le=100)):
        current_owner(request)
        try:
            return financial_page(fact_mart, FinancialQuery(ticker=ticker, query=query, fiscal_year=fiscal_year,
                period=period, metric=metric, as_of=as_of, offset=offset, limit=limit))
        except FileNotFoundError:
            raise HTTPException(503, '财务数据库尚未接入') from None

    return router
