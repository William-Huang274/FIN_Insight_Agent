import pytest

from retrieval.query_bm25 import _QueryBM25, _scores
from retrieval.sec_table_search import table_context
from retrieval.table_lexical_context import apply
from retrieval.text import tokenize
from sec_agent.research_foundation.scoped_report_retrieval import bind, bind_task_report, scoring_terms
from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest


def search(query, translated=None, constraint=None):
    return SourceDocumentRequest(source_space='organization', operation='search',
                                 organization_retrieval_mode='bm25', query=query,
                                 organization_lexical_query=translated, organization_filter=constraint)


def catalog():
    original = dict(registrant_cik='123', company_name='Example Systems Inc.',
                    form='10-K', period_end='2025-01-26')
    return {'annual': original, 'amended': {**original, 'form': '10-K/A'},
            'quarter': {**original, 'form': '10-Q', 'period_end': '2025-04-27'},
            'other_period': {**original, 'period_end': '2024-01-28'}}


def test_verified_report_scope_preserves_amendment_and_fact_terms(monkeypatch):
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', 'nonexistent-test-sec-directory')
    question = search("In Example Systems' Form 10-K/A for the year ended January 26, 2025, "
                      'what did the company say about January shipping and fabless services?')
    selected, proof, receipt = bind(question, catalog())
    assert selected == {'amended'}
    assert receipt['form'] == '10-K/A'
    terms, weights = scoring_terms(question, tokenize(question.query), proof,
                                   {'scoped_bm25_glossary': {'matches': [{'en': 'Fabless'},
                                                                       {'en': 'shipping services'}]}})
    assert weights['26'] == .15 and weights['2025'] == .15
    assert weights['example'] == .55 and weights['fabless'] == 1.20
    assert 'january' in terms and 'january' not in weights
    assert 'shipping' not in weights and 'services' not in weights


def test_chinese_translation_cannot_guess_among_multiple_registers(monkeypatch):
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', 'nonexistent-test-sec-directory')
    question = search('示例公司截至 2025 年 1 月 26 日的年报披露哪些制造环节？',
                      "In Example Systems' annual report for the year ended January 26, 2025, "
                      'what manufacturing stages were disclosed?', {'form': '10-K'})
    assert bind(question, catalog())[0] == set(catalog())
    verified = question.model_copy(update={'organization_filter':
        question.organization_filter.model_copy(update={'issuer_id': '0000000123'})})
    assert bind(verified, catalog())[0] == {'annual'}


def test_original_task_report_scope_keeps_both_named_years_and_exact_copy_bindings(monkeypatch):
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', 'nonexistent-test-sec-directory')
    rows = catalog()
    for name, row in rows.items():
        row['original_filing_key'] = 'original-' + name
        row['issuer_aliases'] = ['示例公司']
    rows['second-binding'] = dict(rows['annual'])
    rows['annual']['fiscal_year'] = rows['second-binding']['fiscal_year'] = '2025'
    rows['wrong-issuer'] = {**rows['annual'], 'registrant_cik': '999', 'issuer_aliases': [],
                            'company_name': 'Wrong Company'}
    row_ids, receipt = bind_task_report('示例公司 2025 财年，年报解释了什么？', rows)
    assert row_ids == {'annual', 'second-binding'}
    assert receipt['filings'] == [{'fiscal_year': '2025', 'original_filing_key': 'original-annual'}]
    row_ids, receipt = bind_task_report('请核对示例公司截至 2024 年 1 月 28 日和 2025 年 1 月 26 日的两份年报。', rows)
    assert row_ids == {'annual', 'second-binding', 'other_period'}
    assert len(receipt['filings']) == 2
    assert bind_task_report('示例公司截至 2025 年 1 月 26 日的库存是多少？', rows) == (None, None)
    rows['other_original'] = {**rows['annual'], 'original_filing_key': 'different-edgar-member'}
    row_ids, receipt = bind_task_report('示例公司 2025 财年年报披露了什么？', rows)
    assert row_ids is None and receipt['status'] == 'unresolved'


@pytest.mark.parametrize('query', [
    "Using Example Systems' 10-Q, how much was cash for three months ended January 26, 2025?",
    "Compare Example Systems' annual report for the year ended January 26, 2025 with another issuer.",
    'What changed in the year ended January 26, 2025?',
    '示例公司哪天发布季度报告？',
])
def test_business_dates_and_comparisons_do_not_narrow_the_report(query):
    assert bind(search(query), catalog()) == (set(catalog()), {}, {})


def test_weights_change_only_query_token_contribution():
    terms = ('annual', 'annual', 'fabless')
    rows = [('annual',), ('fabless',), ('unrelated',)]
    index = _QueryBM25(rows, terms)
    raw, positions, _ = _scores(index, terms)
    adjusted, positions2, _ = _scores(index, terms, {'annual': .25, 'fabless': 1.20})
    assert positions == positions2 == [0, 1]
    assert adjusted == pytest.approx([raw[0] * .25, raw[1] * 1.20, raw[2]])


def test_original_table_context_stops_at_unrelated_text_and_requires_marker():
    from lxml import html
    source = html.fromstring('''<html><body><div>
        <p>Revenue by product was as follows:</p><p><br></p>
        <table><tr><td>Product (1)</td><td>47</td></tr></table>
        <p>(1) Includes support services.</p><p>(2) Unrelated narrative.</p>
        <table><tr><td>Other</td><td>21</td></tr></table>
        </div></body></html>''')
    lead, notes = table_context(source, '/html/body/div/table[1]', 'Product (1) | 47', explicit_lead_ins=True)
    assert lead == {'text': 'Revenue by product was as follows:', 'xpath': '/html/body/div/p[1]'}
    assert [note['marker'] for note in notes] == ['(1)']
    assert table_context(source, '/html/body/div/table[2]', 'Other | 21', explicit_lead_ins=True) == (None, [])


def test_lexical_table_context_needs_same_scope_row_anchor_and_non_footnote_question():
    rows = [{'node_id': 'table', 'parent_document_id': 'a'}, {'node_id': 'lead', 'parent_document_id': 'a'}]
    pack = {'navigation_sha256': 'frozen', 'links': {'table': {'lead_node_id': 'lead',
        'xpath': '/p', 'raw_sha256': 'raw', 'anchor_terms': ['linkedin']}}}
    scores = [2, 9]
    for indices, terms, question in (([0], ['linkedin'], 'revenue'), ([0, 1], ['2025'], 'revenue'),
                                     ([0, 1], ['linkedin'], 'LinkedIn 的脚注说了什么')):
        assert apply(rows, terms, scores, indices, data=pack, navigation_digest='frozen', question=question) == []
        assert scores == [2, 9]
    assert apply(rows, ['linkedin'], scores, [0, 1], data=pack,
                 navigation_digest='frozen', question='LinkedIn revenue')[0]['lead_node_id'] == 'lead'
    assert scores == pytest.approx([8.3, 9])
    with pytest.raises(ValueError, match='wrong_navigation'):
        apply(rows, ['linkedin'], scores, [0, 1], data=pack,
              navigation_digest='another', question='LinkedIn revenue')


def test_note_heading_is_recovered_only_across_adjacent_opening_wrappers():
    from lxml import html

    fragment = ('<p>NOTE 6 — PROPERTY AND EQUIPMENT</p><div><ix:nonnumeric>{}'
                '<p>Property and equipment was as follows:</p><p><br></p>'
                '<table><tr><td>Buildings</td><td>47</td></tr></table></ix:nonnumeric></div>')
    xpath = '/html/body/div/ix:nonnumeric/table'
    original = html.fromstring('<html><body>' + fragment.format('') + '</body></html>')
    lead, _ = table_context(original, xpath, 'Buildings | 47',
                            explicit_lead_ins=True, include_note_heading=True)
    assert lead['heading'] == {'xpath': '/html/body/p', 'text': 'NOTE 6 — PROPERTY AND EQUIPMENT'}
    unrelated = html.fromstring('<html><body>' + fragment.format('<p>Other information.</p>') + '</body></html>')
    lead, _ = table_context(unrelated, xpath, 'Buildings | 47',
                            explicit_lead_ins=True, include_note_heading=True)
    assert 'heading' not in lead


def test_selected_exhibit_locator_discount_preserves_words_used_in_question(monkeypatch):
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', 'nonexistent-test-sec-directory')
    query = "In Example Systems' quarterly earnings release, what was the release date?"
    request = search(query).model_copy(update={'document_id': 'exhibit'})
    scope = {'exhibit': {**catalog()['annual'], 'form': 'EX-99.1'}}
    _, weights = scoring_terms(request, tokenize(query), {}, {}, catalog=scope)
    assert weights['earnings'] == .25 and weights['example'] == .55
    assert 'release' not in weights
    assert scoring_terms(search(query), tokenize(query), {}, {}, catalog=scope)[1] == {}


def test_pinned_balance_weights_are_bound_to_same_original_period_and_company(monkeypatch):
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', 'nonexistent-test-sec-directory')
    question = search('示例公司2025年4月27日季度末的存货总额是多少？',
                      'What is inventory of Example Systems at the end of its fiscal quarter on April 27, 2025?',
                      {'issuer_id': '123', 'period_end': '2025-04-27'})
    scope = {'quarter': catalog()['quarter']}
    terms = tokenize(question.organization_lexical_query)
    _, weights = scoring_terms(question, terms, {}, {}, catalog=scope)
    assert weights['fiscal'] == .25 and weights['example'] == .55
    assert 'inventory' not in weights
    conflicting = question.model_copy(update={'query': question.query.replace('27日', '26日')})
    assert scoring_terms(conflicting, terms, {}, {}, catalog=scope)[1] == {}


def test_only_complete_exhibit_and_units_labels_are_standalone_markers():
    from sec_agent.research_foundation.organization_candidate_index import standalone_marker

    assert standalone_marker('EX-99.1 2 earnings_release.htm EX-99.1 Document Exhibit 99.1')
    assert standalone_marker('(in billions, except percentages and per share amounts)')
    assert not standalone_marker('EX-99.1 2 earnings_release.htm EX-99.2 Document Exhibit 99.1')
    assert not standalone_marker('(in billions, except per share amounts) Revenue was 43.')
