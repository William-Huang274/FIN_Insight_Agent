"""Existing project FTS index and query-local ranking of authorized documents."""
import json
from pathlib import Path
from contextvars import ContextVar

active_lookup = ContextVar("shared_project_report_ranking", default=None)


def once_per_batch(scope, compute):
    """Coalesce only ranking work within the same authorized model batch."""
    from concurrent.futures import Future
    shared=active_lookup.get()
    if shared is None:
        return compute()
    lock,slots=shared
    with lock:
        owner=scope not in slots
        future=slots.setdefault(scope,Future())
    if owner:
        try:
            future.set_result(compute())
        except BaseException as exc:
            future.set_exception(exc)
            raise
    return {k:dict(v) for k,v in future.result().items()}



def index_document(db, object_id, name, pages):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_text_index'").fetchone():
        return  # Task-only stores do not need a project-wide search index.
    if db.execute('SELECT 1 FROM project_text_indexed WHERE id=?',(object_id,)).fetchone():
        return
    text='\n'.join(p['text'] for p in (json.loads(pages) if isinstance(pages,str) else pages))
    db.execute('INSERT INTO project_text_index(object_id,name,text) VALUES(?,?,?)',
               (object_id,name.casefold(),text.casefold()))
    db.execute('INSERT INTO project_text_indexed VALUES(?)',(object_id,))


def ensure_index(db):
    db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS project_text_index USING fts5(object_id UNINDEXED,name,text,tokenize="trigram")')
    db.execute('CREATE TABLE IF NOT EXISTS project_text_indexed(id TEXT PRIMARY KEY)')
    for row in db.execute('SELECT id,name,pages FROM attachments WHERE id NOT IN (SELECT id FROM project_text_indexed)'):
        index_document(db,row['id'],row['name'],row['pages'])


def issuer_groups():
    from sec_agent.research_foundation.market_names import US_STOCKS, HISTORY_NAMES
    names = {"GOOGL": {"goog", "alphabet", "google"}, "AMZN": {"amazon"},
             "MSFT": {"microsoft"}, "NVDA": {"nvidia"}, "AAPL": {"apple"}}
    groups = [{symbol.casefold(), name.casefold(), *names.get(symbol, ())}
              for symbol, name in (*US_STOCKS, *HISTORY_NAMES)]
    return groups


def projection(db, prefix='UPLOAD::'):
    """Resolve FTS rowids once without materializing other projects' text."""
    positions=None
    def fetch(key):
        nonlocal positions
        if positions is None:
            positions=dict(db.execute("SELECT object_id,rowid FROM project_text_index WHERE substr(object_id,1,?)=?",
                                      (len(prefix),prefix)))
        object_id=key if prefix=='UPLOAD::' else prefix+key
        if object_id not in positions:
            return "", ""
        return db.execute("SELECT name,text FROM project_text_index WHERE rowid=? AND object_id=?",
                          (positions[object_id],object_id)).fetchone() or ("","")
    return fetch


def _query_terms(query, metadata):
    """Use the same financial terminology as scoped organization BM25."""
    import os
    from types import SimpleNamespace
    from retrieval.bm25_glossary import BM25Glossary
    from retrieval.scoped_bm25 import scoped_query_terms
    from retrieval.organization_search_needs import scoped_phrases
    glossary=None
    if not query.isascii() and (path:=os.getenv('FINSIGHT_ORGANIZATION_BM25_GLOSSARY_PATH')):
        glossary=BM25Glossary.from_file(path)
    request=SimpleNamespace(query=query,organization_lexical_query=query,
                            organization_filter=None,document_id=None)
    terms, receipt=scoped_query_terms(request,metadata=metadata,glossary=glossary)
    substitutions=[(label,surfaces[0]) for label,surfaces in scoped_phrases(query) if surfaces]
    substitutions.extend((e['zh'],e['en']) for e in receipt.get('scoped_bm25_glossary',{}).get('matches',[]))
    translated=query
    for label,english in substitutions:
        translated=translated.replace(label,' '+english+' ')
    return terms, [translated] if translated!=query else []


def issuer_identity(item):
    """Never join on a free-standing ticker or an unqualified foreign code."""
    import re
    if item.get('lei'):
        return 'LEI::'+str(item['lei'])
    cik=str(item.get('cik') or '')
    if re.fullmatch(r'\d{1,10}',cik) and int(cik):
        return 'CIK::'+cik.zfill(10)
    if str(item.get('source','')).startswith('cninfo') and item.get('org_id'):
        return 'CNINFO::'+str(item['org_id'])
    if item.get('issuer_code') and (item.get('source','').startswith('edinet') or
                                     re.fullmatch(r'E\d{5}',str(item['issuer_code']))):
        return 'EDINET::'+str(item['issuer_code'])


def public_names(root, records):
    """Join approved public-name hints only to identities on visible reports."""
    import unicodedata
    def canonical(text):
        return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    if root is None or not records:
        return {}
    try:
        directory = json.loads((root/'issuer-names.json').read_text(encoding='utf8'))
        legal = {}
        hints = {}
        for entry in directory:
            identity=entry.get("identity") or "LEI::"+entry["lei"]
            for name in entry['legal']:
                legal.setdefault(canonical(name),set()).add(identity)
            for hint in entry['hints']:
                hints.setdefault(canonical(hint),set()).add(identity)
        unique={}
        for name,ids in hints.items():
            if len(ids)==1:
                unique.setdefault(next(iter(ids)),[]).append(name)
        result = {}
        for key,row in records.items():
            item = row.get('item',{})
            lei = issuer_identity(item)
            if lei and lei.startswith('EDINET::') and item.get('issuer_code') and item.get('issuer_english_name') and row.get('issuer'):
                native = legal.get(canonical(row['issuer']), set())
                other = legal.get(canonical(item['issuer_english_name']), set())
                if native == other and len(native)==1:
                    lei = next(iter(native))
            if lei in unique:
                result[key] = sorted(unique[lei])
        return result
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return {}


def report_cards(records, names, approved):
    """Immutable public disclosure navigation only. No notes, tags or uploads."""
    cards = []
    for key,row in records.items():
        item = row.get('item',{})
        digest = item.get('project_text_sha256')
        if (not digest or digest not in approved or row.get('grade')!='disclosure'
                or not (item.get('lei') or item.get('issuer_code'))):
            continue
        text=' '.join(str(t) for t in [item.get('source'), item.get('issuer_english_name'),
                       item.get('issuer_code'),item.get('lei'),*names.get(key,())] if t)
        cards.append(dict(node_id=key, company=row.get('issuer'), fiscal_period=row.get('period'),
                          title=row.get('title'), model_text=text[:1000]))
    return cards


def report_sections(book, cards, windows, cutoff=None):
    """Materialize only explicitly approved public windows; locations are original offsets."""
    result=[]
    for card in cards:
        key=card['node_id']
        if key not in windows:
            continue
        row,pages=book.report_text(key,cutoff)
        sha=row['item']['project_text_sha256']
        grant=windows[key]
        if grant.get('sha')!=sha or row.get('grade')!='disclosure':
            continue
        pdf=row['file']['mime']=='application/pdf'
        if not pdf:
            pages=['\n\n'.join(pages)]
        for page,start,end in grant['ranges']:
            if not (all(type(x) is int for x in (page,start,end)) and 1<=page<=len(pages)
                    and 0<=start<end<=len(pages[page-1])):
                raise ValueError('invalid_approved_document_window')
            for offset in range(start,end,1600):
                text=pages[page-1][offset:min(offset+1800,end)]
                if text.strip():
                    location=dict(offset=offset)
                    if pdf:
                        location['pdf_page']=page
                    result.append(dict(card,node_id=f'{key}:{page}:{offset}:{len(text)}',
                        archive_key=key,location=location,model_text=text))
                if offset+1800>=end:
                    break
    return result


def cached_vectors(directory, keys):
    """Inspect the exact vector keys without initiating any external access."""
    import sqlite3
    import math
    import time
    from contextlib import closing
    from sec_agent.adapters.local_records import _unpack
    path=directory/"vectors"/"records-v1.sqlite"
    if not path.is_file():
        return 0
    count=0
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        for key in keys:
            row=db.execute("SELECT value FROM records WHERE key=? AND (expires IS NULL OR expires>?)",
                           (key,time.time())).fetchone()
            if row:
                data=_unpack(json.loads(row[0]))
                if (isinstance(data,list) and len(data)==1024 and any(data)
                        and all(type(v) in (int,float) and math.isfinite(v) for v in data)):
                    count+=1
    return count


def report_receipt(book,policy,sections,api,*,directory=None):
    """Write navigation metadata, no source text, for only the authorized selection."""
    from hashlib import sha256
    from retrieval.source_hybrid import CachedRetrieval,source_chunks
    from tempfile import NamedTemporaryFile
    directory=directory or book.path.parent/'report-search'/book.s
    cache=CachedRetrieval(None,api,'report-body-v1:'+book.s)
    records={}
    for key,grant in policy['windows'].items():
        selected=[s for s in sections if s["archive_key"]==key]
        keys=[cache.key("vector",v["text"]) for v in source_chunks(selected)]
        if not keys:
            raise ValueError("empty_approved_windows")
        row,pages=book.report_text(key)
        if row["item"]["project_text_sha256"]!=grant["sha"]:
            raise ValueError("changed_project_text")
        if row["file"]["mime"]!="application/pdf":
            pages=["\n\n".join(pages)]
        whole=grant["ranges"]==[[n,0,len(t)] for n,t in enumerate(pages,1) if t.strip()]
        records[key]=dict(keys=keys,whole=whole,grant=sha256(json.dumps(grant,sort_keys=True).encode()).hexdigest())
    payload=dict(scope=book.s,records=records,embedding_model=api.embedding_model,rerank_model=api.rerank_model)
    directory.mkdir(exist_ok=True,parents=True)
    with NamedTemporaryFile("w",dir=directory,delete=False,encoding="utf-8") as out:
        json.dump(payload,out)
    Path(out.name).replace(directory/"body-readiness.json")
    return payload


def prepare_report_sections(book, policy, api, *, record_only=False):
    """Administrative incremental build. Never run during an ordinary search."""
    from retrieval.source_hybrid import prepare_source_index
    root=book.path.parent/'report-search'
    if policy.get('allow_body') is not True:
        raise ValueError('public_body_permission_required')
    windows=policy['windows']
    records={key:book.detail(key) for key in windows}
    if any(not r['allowed'] for r in records.values()):
        raise ValueError('inactive_project_document')
    cards=report_cards(records,public_names(root,records),policy['hashes'])
    sections=report_sections(book,cards,windows)
    if set(windows)!={r['archive_key'] for r in sections}:
        raise ValueError('approved_manifest_mismatch')
    if record_only:
        return report_receipt(book,policy,sections,api)
    receipt=prepare_source_index(sections,'report-body-v1:'+book.s,str(root/book.s/'vectors'),api)
    report_receipt(book,policy,sections,api)
    return dict(receipt,locations=[r['node_id'] for r in sections])


def active_report_index(directory, policy):
    """Pointer covers navigation only. The caller still enforces the live source grant."""
    from hashlib import sha256
    from contextlib import closing
    import sqlite3
    path=directory/"releases.sqlite"
    if not path.exists():
        return directory,"text-embedding-v4"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        entry=db.execute("SELECT current FROM routing WHERE id=1").fetchone()
    if not entry or entry[0]=="legacy":
        return directory,"text-embedding-v4"
    import re
    if not re.fullmatch("[a-f0-9]{64}",entry[0]):
        raise ValueError("invalid_project_release")
    dest=directory/"releases"/entry[0]
    state=json.loads((dest/"sealed.json").read_text(encoding="utf8"))
    config=state["config"]
    if (sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()!=entry[0]
            or config["policy"]!=sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()
            or config["scope"]!=directory.name
            or config["model"] not in ("text-embedding-v4","qwen3.7-text-embedding")
            or config["pipeline"]!="report-body-v1" or config["dimensions"]!=1024
            or not (dest/"vectors"/"records-v1.sqlite").is_file()):
        raise ValueError("stale_project_release")
    return dest,config["model"]


def rank_report_sections(book, query, cards, windows, literal, cutoff=None, api=None, *, selected=None):
    from retrieval.source_hybrid import rank_sources
    from retrieval.qwen_api import QwenRetrieval
    from retrieval.text import tokenize
    from retrieval.query_bm25 import lexical_scores
    import os
    sections=report_sections(book,cards,windows,cutoff)
    if not sections:
        return literal
    terms,_=_query_terms(query,{})
    scores,_,valid=lexical_scores([tokenize(r['model_text']) for r in sections],terms)
    lexical=([sections[i] for i in sorted(range(len(sections)), key=lambda i:-scores[i]) if scores[i]>0]
             if valid else [])
    owned=api is None
    directory,model=selected or (book.path.parent/'report-search'/book.s,'text-embedding-v4')
    api=api or QwenRetrieval(os.environ['QWEN_API_KEY'],embedding_model=model,timeout=8)
    if api.embedding_model!=model:
        raise ValueError('embedding_space_mismatch')
    try:
        ranked,receipt=rank_sources(sections,query,'report-body-v1:'+book.s,lexical,
            path=str(directory/'vectors'),api=api,diagnostics=True)
    finally:
        if owned:
            api.close()
    result={}
    for section in ranked:
        key=section['archive_key']
        if key in result:
            continue
        # New dense candidates remain visibly non-citable until a fresh authorized read.
        result[key]=dict(literal.get(key,dict(match_kind='semantic_lead',matched_terms=[])),
                         read_location=section['location'],retrieval_mode=receipt['mode'],
                         dense_candidate=section['node_id'] in receipt['dense_node_ids'])
    for key,row in literal.items():
        result.setdefault(key,row)
    # Keep exact document hits ahead of semantic-only leads, preserve lexical
    # coverage for any document that has no approved vectors.
    return dict(sorted(result.items(),key=lambda pair:(
        pair[1]['match_kind']!='literal',pair[0] not in literal)))


def rerank_reports(root, scope, query, cards, literal, api=None):
    from retrieval.source_hybrid import rank_sources
    from retrieval.qwen_api import QwenRetrieval
    import os
    owned = api is None
    api = api or QwenRetrieval(os.environ['QWEN_API_KEY'],timeout=8)
    try:
        by_key={c['node_id']:c for c in cards}
        ranked, receipt=rank_sources(cards,query,'reports-v1:'+scope,
            [by_key[k] for k in literal if k in by_key],path=str(root/scope/'vectors'),api=api)
        # Only re-order qualified candidates. Never manufacture a hit from
        # nearest neighbours or omit unindexed/long-tail lexical matches.
        ordered=iter(c['node_id'] for c in ranked if c['node_id'] in literal)
        seen={c['node_id'] for c in ranked}
        order=[next(ordered) if k in seen else k for k in literal]
        return {k:dict(literal[k],retrieval_mode=receipt['mode']) if k in seen else literal[k] for k in order}
    finally:
        if owned:
            api.close()


def ranked(query, records, fetch, *, names=None, projection_ids=None):
    """Use the organization plan and BM25 on an already authorized projection.

    fetch returns a single search surface at a time. No snippet from this
    projection is evidence. Readers must reopen by key under their own grants.
    """
    from types import SimpleNamespace
    from retrieval.text import tokenize
    from retrieval.query_bm25 import lexical_scores
    from .organization_query_plan import plan_query, select_planned
    from .history_discovery import Discovery, _positions
    if not records or not query.strip():
        return {}
    metadata = {}
    for key, row in records.items():
        item = row.get('item', {})
        source = item.get('source')
        company = row.get('issuer') or item.get('issuer_english_name')
        kind = {'edinet_public_half_year_reports': 'interim',
                'edinet_public_annual_reports': 'annual',
                'fca_nsm_annual_reports': 'annual', 'esef_reports': 'annual'}.get(source)
        period = row.get('period') or ''
        metadata[key] = dict(company_name=company, period_end=period, report_kind=kind,
                             calendar_annual_year=period[:4] if kind == 'annual' and period.endswith('-12-31') else None)
    # Distinct registered scripts of the same issuer share one scope, while
    # partial company tokens (or names in a peer's text) never create an ID.
    catalog = dict(metadata)
    names = names or {}
    for key,row in records.items():
        item = row.get('item',{})
        issuer = issuer_identity(item)
        if issuer:
            entry=metadata[key]
            entry['issuer_id']=issuer
            for i,name in enumerate(names.get(key,())):
                catalog[(key,i)]=dict(entry,company_name=name)
            if item.get('issuer_english_name'):
                catalog[(key,'en')]=dict(entry,company_name=item['issuer_english_name'])
    plan = plan_query(query, catalog, policy='conservative.v5')
    eligible, _ = select_planned(metadata, plan)
    if projection_ids is not None:
        projection_ids.extend(eligible)
    aliases = [g for g in issuer_groups() if any(_positions(query.casefold(), a) for a in g)]
    hints = sorted(aliases[0]) if len(aliases)==1 else []
    hints.extend(plan['constraint'].get('company_names',[]))
    discovery = Discovery(SimpleNamespace(query=query, aliases=hints))
    tokens, alternatives = _query_terms(query, {k: metadata[k] for k in eligible})
    variants=[Discovery(SimpleNamespace(query=q, aliases=hints)) for q in alternatives]
    windows, results = [], []
    for key, row in records.items():
        if key not in eligible:
            continue
        name, text = fetch(key)
        title = ' '.join((row['title'],name,row.get('issuer') or '',row.get('period') or '',
                          row.get('purpose') or '', ' '.join(names.get(key,())),
                          ' '.join(row.get('tags') or [])))
        info = dict(kind='document', title=title)
        exact = query.casefold() in title.casefold() or query.casefold() in text.casefold()
        score = discovery.match(info, text or title)
        if not score and not exact:
            for variant in variants:
                score=variant.match(info,text or title)
                if score:
                    break
        if not exact and not score:
            continue
        # Prefer a term in a declared issuer name over a passing mention in
        # another filing. Never turn this partial match into an issuer ID.
        declared = (row.get('issuer') or '',row.get('item',{}).get('issuer_english_name') or '')
        info['issuer_term'] = any(
            len(word)>=3 and not word.isdigit() and _positions(query.casefold(),word)
            for label in declared if label for word in tokenize(label)[:1])
        at = info.get('read_offset',0)
        windows.append(tokenize(title[:1024]+' '+text[at:at+1600]))
        results.append((key,exact,score[0] if score else 0,info))
    if not results:
        return {}
    scores, _, valid = lexical_scores(windows,tokens)
    order = sorted(range(len(results)),key=lambda i:(
        results[i][3]['issuer_term'], results[i][1], bool(results[i][3].get('matched_requested_metric')),
        len(results[i][3].get('matched_terms',[])),float(scores[i]) if valid else 0,results[i][2]),reverse=True)
    return {results[i][0]:dict(match_kind='literal' if results[i][1] else 'related',
                               matched_terms=results[i][3].get('matched_terms',[])[:6]) for i in order}


def reading_lead(query, pages):
    """Rank discontiguous words in one document. Return a lead, never a verbatim hit."""
    from .history_discovery import Discovery
    from types import SimpleNamespace
    if not query.strip():
        return
    _, alternatives=_query_terms(query,{})
    best = None
    for q in [query,*alternatives]:
        discovery = Discovery(SimpleNamespace(query=q,aliases=[]))
        if len(discovery.groups)<2:
            continue
        for i,text in enumerate(pages):
            info = dict(title='',kind='document')
            score = discovery.match(info,text)
            if score and len(info['matched_terms'])>=2 and (not best or score>best[0]):
                best = score,i,info
    if best:
        return best[1],best[2]
