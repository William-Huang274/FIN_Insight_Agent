from hashlib import sha256
from types import SimpleNamespace

from retrieval.library_source_bundle import text_digest
from retrieval.qwen_api import RetrievalResponse
from retrieval.rerank_document_context import SCOPED_SEC_INSTRUCTION, with_document_context
from retrieval.scoped_reranking import ScopedReranker
from retrieval.sec_table_search import include_complete_table_windows
from sec_agent.research_foundation.organization_candidate_index import standalone_marker
from sec_agent.research_foundation.organization_document_catalog import load, publish, publish_from_receipts
from sec_agent.research_foundation import source_verification_cache as proof


def test_standalone_markers_do_not_include_values_or_substantive_notes():
    assert all(standalone_marker(t) for t in (
        'Table of Contents', 'Refer to accompanying notes.', '· —', '(In millions)'))
    assert all(not standalone_marker(t) for t in (
        '297', '(297)', '$', 'Deferred Revenue', 'Table of Contents\nRevenue', '(1) In millions, except per share'))


def test_catalog_publication_accepts_existing_and_candidate_source_receipts(tmp_path, monkeypatch):
    items = [{'resource_id': n, 'ref': {'version_id': n}} for n in ('prior', 'current')]
    manifest = {'organization_id': 'organization', 'research_as_of': '2026-06-30',
                'retrieval_index': {'release_id': 'release', 'index_digest': 'a' * 64}, 'inputs': items}
    version = {'store': 'fixed', 'tokens': {r['resource_id']: 'revision' for r in items}}
    store_path = tmp_path/'test.sqlite'
    store_path.touch()
    monkeypatch.setattr(proof, 'versions', lambda observer: version)
    reader = SimpleNamespace(
        _grant=lambda: ({}, manifest, None), _after=lambda before: None,
        workspace=SimpleNamespace(library=SimpleNamespace(documents=SimpleNamespace(path=store_path))))
    descriptors = {}
    for contract, item in zip((proof.PROOF_CONTRACT, proof.CANDIDATE_PROOF_CONTRACT), items, strict=True):
        cache = proof.SourceVerificationCache(tmp_path, contract=contract)
        descriptor = {'ref': item['ref'], 'metadata': {'company_name': item['resource_id']}, 'original_metadata': {}}
        descriptors[item['resource_id']] = descriptor
        cache.put(cache.key(version, item, manifest), {**descriptor, 'version': {'ref': item['ref']}})
    previous = publish(tmp_path, manifest, descriptors)
    assert previous == publish_from_receipts(reader, tmp_path)
    assert {doc: info['metadata']['company_name'] for doc, info in load(tmp_path, manifest).items()} == {
        'prior': 'prior', 'current': 'current'}


def test_table_window_hash_uses_only_a_verified_adjacent_lead_in():
    table = '[TABLE: original cell order; merged cells require original view]\nRevenue | 297\n[/TABLE]'
    lead = 'The following table shows revenue for the nine months ended June 30.'
    text = 'Earlier outlook\n\n' + lead + '\n\n' + table
    bundle = {'source': {'id': 'source', 'digest': text_digest(text)}, 'text': text, 'parents': [], 'chunks': []}
    [chunk] = include_complete_table_windows(bundle)['chunks']
    assert chunk['context'] == lead
    assert chunk['body'] == table
    assert chunk['embedding_input_sha256'] == text_digest(lead + '\n' + table)
    assert text[chunk['source_char_start']:chunk['source_char_end']] == table
    assert not chunk['parsed_table_window']['numeric_fact_authority']
    unrelated = lead + '\n\nUnaudited results.\n\n' + table
    [other] = include_complete_table_windows({
        **bundle, 'text': unrelated, 'source': {'id': 'source', 'digest': text_digest(unrelated)}})['chunks']
    assert other['context'] == 'Table'


def test_rerank_uses_verified_catalog_and_separate_cache_for_new_context(tmp_path):
    class Stub:
        rerank_model = 'qwen3.7-text-rerank'
        calls = []

        def rerank(self, query, documents, **options):
            self.calls.append((documents, options))
            return RetrievalResponse([{'index': 0, 'relevance_score': 1.0}], {}, None, self.rerank_model)

    body = '(1) Deferred revenue was $297 million during the quarter.'
    row = {'node_id': 'one', 'parent_document_id': 'filing', 'content': body,
           'content_sha256': sha256(body.encode()).hexdigest(), 'embedding_context': 'Property and Equipment'}
    candidates = with_document_context([row], {
        'filing': {'issuer': 'Issuer', 'form': '10-Q', 'period_end': '2026-06-30'}})
    api = Stub()
    reranker = ScopedReranker(tmp_path / 'rerank.sqlite', api)
    args = {'scope': 'organization:test', 'index_digest': 'a' * 64, 'check_access': lambda: None}
    _, old = reranker.rank('How much was deferred revenue?', candidates, **args)
    change = {'instruct': SCOPED_SEC_INSTRUCTION, 'include_projection_context': False}
    _, updated = reranker.rank('How much was deferred revenue?', candidates, **args, **change)
    _, warmed = reranker.rank('How much was deferred revenue?', candidates, **args, **change)
    assert old['request_key'] != updated['request_key'] == warmed['request_key']
    assert warmed['provider_calls'] == 0 and len(api.calls) == 2
    [prior], _ = api.calls[0]
    [document], options = api.calls[1]
    assert 'Property and Equipment' in prior and 'Property and Equipment' not in document
    assert body in document and '2026-06-30' in document and 'Issuer' in document
    assert options['instruct'] == SCOPED_SEC_INSTRUCTION
