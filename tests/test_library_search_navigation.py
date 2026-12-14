"""Public search previews are locators. Only eligible reads return citable source text."""
from hashlib import sha256

from sec_agent.research_foundation.research_library import _search_preview, open_library, publish_library
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest


def test_original_route_is_unique_readable_issuer_filing_and_date_bound(tmp_path):
    import json
    import sqlite3
    from sec_agent.research_foundation.research_library import ResearchLibrary
    path = tmp_path / 'published.sqlite'
    text = 'Revenue for the period, in millions 12,345'
    digest = sha256(text.encode()).hexdigest()
    publish_library(path, [], public_sources_confirmed=True, public_nodes=[dict(
        parent_document_id='SRC::'+name, node_id=name, content=text, content_sha256=digest,
        title=name, stable_url='https://example.org/'+name, publication_date='2025-04-01')
        for name in ('primary','old','other','duplicate')])
    with sqlite3.connect(path) as db:
        for name,issuer,accession in [('primary','A','1'), ('old','A','1'), ('other','B','1'), ('duplicate','B','1')]:
            db.execute('UPDATE sources SET metadata=json_patch(metadata,?),access_state=? WHERE id=?',
                       (json.dumps(dict(entity_id=issuer, accession=accession, category='filing')),
                        'superseded_parse' if name=='old' else 'readable','SRC::'+name))
    manifest = path.with_suffix('.sqlite.manifest.json')
    manifest.write_text(json.dumps({**json.loads(manifest.read_text(encoding='utf8')),
                                    'sha256': sha256(path.read_bytes()).hexdigest()}), encoding='utf8')
    library = ResearchLibrary(path)
    def route(day, issuer, accession):
        row = dict(entity_id=issuer, accession=accession, value='12345000000', unit='USD')
        library._original_routes([row], day, filings=True)
        return row.get('original_lookup')
    assert not route('2025-03-31','A','1')
    assert not route('2025-04-01','B','1')
    assert not route('2025-04-01','A','missing')
    selection = route('2025-04-01','A','1')
    assert selection['document_id']=='SRC::primary'
    hit, = library.navigate(SourceDocumentRequest.model_validate(selection),'2025-04-01').items
    assert hit['result_state']=='retrieval_candidate' and not hit.get('writer_citable')
    read = SourceDocumentRequest.model_validate(hit['readback'])
    assert library.navigate(read,'2025-04-01').items[0]['passage']==text
    assert not library.navigate(read,'2025-03-31').items


def test_search_finds_late_disclosure_and_readback_rechecks_cutoff(tmp_path):
    path = tmp_path / 'published.sqlite'
    text = 'Intro ' * 600 + 'Operating\nmargin decreased to 42% following changes.' + ' End' * 90
    digest = sha256(text.encode()).hexdigest()
    publish_library(path, [], public_sources_confirmed=True, public_nodes=[dict(
        parent_document_id='SRC::example', node_id='original', content=text, content_sha256=digest,
        title='Annual report', stable_url='https://example.org/annual', publication_date='2025-04-01')])
    library = open_library(path)
    request = SourceDocumentRequest(source_space='library', operation='search', query='operating margin',
                                    document_id='SRC::example')
    search = library.navigate(request, '2025-04-01')
    hit, = search.items
    assert hit['result_state'] == 'retrieval_candidate' and not hit.get('writer_citable')
    assert hit['match_offset'] == text.index('Operating')
    assert '42%' in hit['preview'] == text[hit['preview_start']:hit['preview_end']]
    read = SourceDocumentRequest.model_validate(hit['readback'])
    assert not library.navigate(read, '2025-03-31').items
    original, = library.navigate(read, '2025-04-01').items
    assert original['passage'] == text and original['writer_citable']
    assert original['content_sha256'] == hit['digest'] == digest
    assert original['node_id'] == hit['node_id']
    direct = request.model_copy(update={"operation":"read"})
    assert not library.navigate(direct, "2025-03-31").items
    assert not library.navigate(direct.model_copy(update={"query":"nonexistentword"}), "2025-04-01").items
    assert library.navigate(direct, "2025-04-01").items[0]["passage"] == text
    small = read.model_copy(update={'max_characters':100})
    blocked = library.navigate(small, '2025-04-01')
    assert not blocked.items and blocked.execution_receipt.status == 'coverage_boundary'
    attempt, = blocked.execution_receipt.attempts
    assert attempt['required_characters'] == len(text)
    retry = SourceDocumentRequest.model_validate(attempt['readback'])
    assert retry.max_characters == len(text) and retry.node_id == read.node_id
    assert library.navigate(retry, '2025-04-01').items[0]['passage'] == text
    assert not library.navigate(retry, '2025-03-31').execution_receipt.attempts


def test_document_read_keeps_verified_continuation_separate(tmp_path, monkeypatch):
    import json
    from retrieval.library_chunks import build_chunks
    path = tmp_path / "public.sqlite"
    seam = "The consolidated measure is defined according to the following approved policy for this account"
    data = [("A",0,"heading\n"+seam), ("A",1,seam+" less disposals"),
            ("A",2,"unrelated continuation"), ("B",1,seam+" wrong company")]
    publish_library(path, [], public_sources_confirmed=True, public_nodes=[
        dict(parent_document_id="SRC::"+doc, node_id=doc+str(n), section_path=f"text-part:{n}",
             content=text, content_sha256=sha256(text.encode()).hexdigest(), title=doc,
             stable_url="https://example.org/"+doc, publication_date="2025-04-01")
        for doc,n,text in data])
    build_chunks(path)
    manifest = path.with_suffix(".sqlite.manifest.json")
    manifest.write_text(json.dumps({**json.loads(manifest.read_text(encoding="utf8")),
                                    "sha256": sha256(path.read_bytes()).hexdigest()}), encoding="utf8")
    lib = open_library(path)
    def no_scan(*args, **kwargs):
        raise AssertionError("narrow reads should not traverse the global FTS ranking")
    monkeypatch.setattr(lib, "search_chunk_ids", no_scan)
    def read(day="2025-04-01", **kwargs):
        return lib.navigate(SourceDocumentRequest(source_space="library", operation="read",
                            document_id="SRC::A", **kwargs), day)
    first, = read(query="heading").items
    assert not read(query="wrong").items
    key = first["node_id"]
    page = read(node_id=key)
    assert page.total_matches == 2
    a, b = page.items
    assert a["passage"] == data[0][2] and b["passage"] == data[1][2]
    assert b["continues_node"] == key and b["passage_id"] != a["passage_id"]
    assert len(read(node_id=b["node_id"]).items) == 1
    for restrictions in [dict(limit=1), dict(max_characters=len(a["passage"])+1)]:
        only, = read(node_id=key, **restrictions).items
        assert only["context_readbacks"][-1]["node_id"] == b["node_id"]
    assert not read(day="2025-03-31",node_id=key).items


def test_unordered_terms_unicode_and_semantic_only_results_keep_original_offsets():
    body = 'ß🙂价格 ' + '目录' * 400 + '销量与价格发生变化' + '附录' * 300
    node = dict(body=body, source_id='s', id='n')
    hit = _search_preview(node, '价格 销量')
    assert hit['match_offset'] == body.index('销量')
    assert '销量与价格' in hit['preview'] == body[hit['preview_start']:hit['preview_end']]
    other = _search_preview(node, 'unmatched [term]')
    assert other['match_offset'] is None and other['preview_start'] == 0
    assert other['readback'] == dict(source_space='library', operation='read', document_id='s', node_id='n')


def test_readback_requests_enough_room_for_a_long_node():
    node = dict(body='前言' * 13000 + '披露', source_id='s', id='n')
    hit = _search_preview(node, '披露')
    assert hit['readback']['max_characters'] == len(node['body'])
    assert hit['preview_end'] == len(node['body'])
