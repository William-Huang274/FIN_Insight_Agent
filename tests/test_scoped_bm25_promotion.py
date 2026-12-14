import json

from sec_agent.research_foundation.source_document_navigation import SourceDocumentRequest
from retrieval.bm25_glossary import BM25Glossary, FORMAT
from retrieval.scoped_bm25 import query_terms, reorder_evidence, scoped_query_terms


def request(query, translated=None):
    return SourceDocumentRequest(source_space='organization', operation='search',
                                 organization_filter={'issuer_id':'101','period_end':'2025-12-31'},
                                 organization_retrieval_mode='bm25', query=query,
                                 organization_lexical_query=translated)


def test_verified_exhibit_locator_is_removed_only_from_opening_scope():
    req = request('According to Exhibit 99.1, what was the value of the 77.2% ratio?').model_copy(
        update={'document_id': 'filing'})
    terms = query_terms(req, metadata={'filing': {'form': 'EX-99.1'}})
    assert {'77', '2', 'ratio'} <= set(terms)
    assert not {'exhibit', '99', '1'} & set(terms)
    assert 'exhibit' in query_terms(req, metadata={'filing': {'form': 'EX-99.2'}})
    answer = req.model_copy(update={'query': 'Which exhibit number contained the announcement?'})
    assert 'exhibit' in query_terms(answer, metadata={'filing': {'form': 'EX-99.1'}})


def test_translated_search_uses_source_terms_without_touching_other_inventory_metrics():
    req = request('无厂模式涉及哪些生产环节？', 'Which production steps use a no-factory manufacturing model?')
    assert 'fabless' in query_terms(req)
    req = request('存货总余额和存货拨备是多少？', 'What were total inventory balances and inventory provisions?')
    assert {'total', 'inventories', 'inventory', 'provisions'} <= set(query_terms(req))


def rank(query, *texts, translated=None):
    req = request(query, translated)
    rows = [dict(node_id=str(i), content=text) for i, text in enumerate(texts)]
    return reorder_evidence(rows, req, query_terms(req))


def test_local_glossary_adds_only_longest_unmapped_term_without_replacing_original_words():
    pack = BM25Glossary(json.dumps({'format': FORMAT, 'source_sha256': 'a' * 64, 'entries': [
        ['无厂模式','fabless',['source-one']],
        ['无厂模式产业','fabless industry',['source-two']],
        ['经营现金流','cash flows from operations',['source-three']],
        ['经营现金','operating cash',['source-three']],
    ]}).encode())
    req = request('无厂模式产业的经营现金流如何变化？', 'How did operating cash flow change?')
    baseline = query_terms(req)
    terms, receipt = scoped_query_terms(req, metadata={}, glossary=pack)
    assert terms[:len(baseline)] == baseline
    assert terms[len(baseline):] == ('fabless','industry')
    assert receipt['scoped_bm25_glossary'] == {'sha256': pack.sha256, 'matches': [{
        'zh':'无厂模式产业', 'en':'fabless industry', 'sources':('source-two',),
        'added_terms':['fabless','industry'],
    }]}


def test_glossary_skips_explicitly_excluded_terms_and_records_already_present_terms():
    pack = BM25Glossary(json.dumps({'format': FORMAT, 'source_sha256': 'b' * 64, 'entries': [
        ['无厂模式','fabless',['source-one']],
        ['递延收入','deferred revenue',['source-two']],
    ]}).encode())
    req = request('只看递延收入，不包括无厂模式。', 'What is deferred revenue?')
    terms, receipt = scoped_query_terms(req, metadata={}, glossary=pack)
    assert terms == query_terms(req)
    assert receipt['scoped_bm25_glossary']['matches'] == [{
        'zh':'递延收入', 'en':'deferred revenue', 'sources':('source-two',), 'added_terms':[],
    }]
    assert scoped_query_terms(request('What is deferred revenue?'), metadata={}, glossary=pack)[1] == {}
    raw = request('截至该日递延收入是多少？')
    assert scoped_query_terms(raw, metadata={}, glossary=pack) == (query_terms(raw), {})


def test_exact_quoted_phrase_prefers_one_contiguous_statement():
    rows, receipt = rank('Find "share repurchase authorization"',
                         'We repurchase shares. The authorization relates to a share plan.',
                         'Share repurchase | authorization',
                         'We maintained a share repurchase authorization.')
    assert [row['node_id'] for row in rows] == ['2','0','1']
    assert receipt['original_rank'] == 3


def test_promotion_does_not_replace_documented_metric_with_another_metric():
    rows, receipt = rank('How much did operating cash flow rise during the nine months?',
                         'Operating cash flow rose due to timing of payables.',
                         'During the nine months, gross margin increased to 37.7%.')
    assert rows[0]['node_id'] == '0'
    assert receipt['blocked_evidence_promotion']['lost_concepts'] == ['operating_cash_flow']


def test_protection_keeps_interior_calendar_date_separate_from_report_period():
    rows, receipt = rank('How much unearned revenue was expected to be recognized in the three months ending June 30, 2026?',
                         'Three Months Ending | June 30, 2026 | 7,200',
                         'Unearned revenue expected to be recognized in future periods was $21 billion.')
    assert rows[0]['node_id'] == '0'
    assert receipt['blocked_evidence_promotion']['lost_dates'] == ['2026-06-30']


def test_specific_financing_receivable_terms_protect_the_leading_evidence():
    rows, receipt = rank('How much were our losses on lease financing receivables?',
                         'The increase in lease financing receivables reflects customer activity.',
                         'Credit losses on trade receivables were $6 million for the financing business.')
    assert rows[0]['node_id'] == '0'
    assert receipt['blocked_evidence_promotion']['lost_concepts'] == ['financing_receivables']


def test_candidate_preserving_requested_fields_can_still_move_first():
    rows, receipt = rank('How much did operating cash flow increase during the nine months?',
                         'Operating cash flow increased during the nine months.',
                         'During the nine months, the increase in operating cash flow totaled $6 million.')
    assert [row['node_id'] for row in rows] == ['1','0']
    assert receipt['original_rank'] == 2


def test_cash_flow_amount_cannot_be_replaced_by_a_different_cash_flow():
    rows, receipt = rank(
        '九个月经营活动现金流增加多少，主要原因是什么？',
        'For the nine months, net cash provided by operating activities increased by $12 million. '
        'The increase was due to the timing of customer payments.',
        'For the nine months, net cash used in financing activities increased by $3 million. '
        'That was due to debt repayments. Free cash flow reflects cash provided by operating activities.',
        translated='Over the nine months, how much did cash flow from operating activities increase, and why?',
    )
    assert rows[0]['node_id'] == '0'
    assert receipt.get('amount_context_promoted') != '1'


def test_lease_acquisition_row_is_not_replaced_by_period_end_gross_assets():
    req = request('第二财季通过融资租赁取得了多少设备？',
                  'How many assets were acquired through finance leases in the second quarter?')
    rows = [
        dict(node_id='table', content='Three Months Ended June 30 | Six Months Ended June 30\n'
             'Property and equipment acquired under finance leases | 103 | 224',
             original_source={'original_table': {'original_period_headers': [
                 {'text': 'Three Months Ended June 30'}, {'text': 'Six Months Ended June 30'}]}}),
        dict(node_id='balance', content='Gross assets acquired under finance leases were $9 million as of June 30.'),
    ]
    ranked, receipt = reorder_evidence(rows, req, query_terms(req))
    assert ranked[0]['node_id'] == 'table'
    assert receipt['blocked_evidence_promotion']['lost_concepts'] == ['leased_asset_acquisition']


def test_compound_scoped_term_and_excluded_period_are_kept_distinct():
    req = request('提前偿还债务确认多少损失，只看当季，不看九个月合计？',
                  'How much loss was recognized from early debt repayment this quarter, not the nine-month total?')
    terms = query_terms(req)
    assert {'debt', 'prepayments', 'loss', 'quarter'} <= set(terms)
    assert 'nine-month' not in terms


def test_contiguous_metric_and_amount_can_beat_unrelated_operating_margin():
    rows, receipt = rank(
        '网络分部营业利润增长了多少美元和百分比？',
        'Networking segment revenue grew by $3 billion. Operating margin increased by 90 basis points.',
        'Networking segment earnings from operations increased by $12 million, or 14.7%.',
        translated='By how many dollars and percentage points did operating income of the network segment grow?',
    )
    assert rows[0]['node_id'] == '1'
    assert receipt['supported_phrase_promoted'] == '1'


def test_phrase_promotion_does_not_swap_nine_months_for_six_months():
    rows, _ = rank(
        '九个月经营活动现金流增加多少，主要原因是什么？',
        'For the nine months, net cash provided by operating activities increased by $12 million. '
        'The increase was due to the timing of customer payments.',
        'For the six months, cash provided by operating activities increased by $7 million due to higher revenue.',
        translated='Over nine months, how much did cash flow from operating activities increase, and why?',
    )
    assert rows[0]['node_id'] == '0'


def test_phrase_promotion_preserves_both_requested_accounting_bases():
    rows, receipt = rank(
        '当季 GAAP 和非 GAAP 营业利润率各是多少？',
        'Operating profit margins: GAAP of 11.4%; non-GAAP of 16.2%.',
        'Networking revenue was $3 billion, at a 22.0% operating profit margin.',
        translated='What were GAAP and non-GAAP operating margins this quarter?',
    )
    assert rows[0]['node_id'] == '0'
    assert 'supported_phrase_promoted' not in receipt


def test_report_date_phrase_keeps_quarter_from_the_original_query():
    req = request('截至 7 月 31 日财季的新闻稿在哪个附件？',
                  'Which exhibit contains the release for the fiscal year ended July 31?')
    terms = query_terms(req)
    assert 'quarter' in terms
    assert 'year' not in terms


def test_phrase_promotion_does_not_borrow_a_reason_from_another_paragraph():
    rows, receipt = rank(
        '什么推动了数据中心收入增长？',
        'Data Center revenue grew in the current period.',
        'Data Center revenue grew by $10 million.\n\nThe increase was due to lower freight costs.',
        translated='What drove the growth in data center revenue?',
    )
    assert rows[0]['node_id'] == '0'
    assert not receipt


def test_scoped_directory_keeps_the_business_name_with_the_registered_abbreviation(tmp_path, monkeypatch):
    cache = tmp_path / '_reference'
    cache.mkdir()
    (cache / 'company_tickers.json').write_text(json.dumps({
        '0': {'cik_str': 101, 'title': 'Aster Birch Capital Corporation', 'ticker': 'ABC'},
        '1': {'cik_str': 102, 'title': 'Other Corp', 'ticker': 'OTHER'},
    }), encoding='utf-8')
    monkeypatch.setenv('FINSIGHT_SEC_CACHE_DIR', str(tmp_path))
    req = request('金融服务部门承担哪些职能？', 'Which functions does Aster Birch Capital perform globally?')
    metadata = {'source': {'registrant_cik': '101'}}
    terms = query_terms(req, metadata=metadata)
    assert {'abc', 'financial', 'services'} <= set(terms)
    assert 'aster' not in terms
    assert 'abc' not in query_terms(req, metadata={'source': {'registrant_cik': '102'}})
    numeric = request('营业利润增长多少？', 'How much did Aster Birch Capital operating income rise?')
    assert 'aster' in query_terms(numeric, metadata=metadata)
    rows = [dict(node_id='overview', content='We perform a range of functions globally.'),
            dict(node_id='unit', content='Aster Birch Capital Financial Services provides financing and asset management.')]
    ranked, _ = reorder_evidence(rows, req, terms, metadata=metadata)
    assert ranked[0]['node_id'] == 'unit'


def test_explicit_filing_locator_does_not_score_generic_annual_report_words():
    raw = "Looking in the company's annual report, how much repurchase authorization remained?"
    req = request(raw)
    assert 'annual' in query_terms(req)
    bound = req.model_copy(update={'organization_filter': req.organization_filter.model_copy(update={'form': '10-K'})})
    assert 'annual' not in query_terms(bound)
    assert {'repurchase', 'authorization'} <= set(query_terms(bound))


def test_reviewed_lease_end_phrase_requires_a_source_statement_of_choices():
    rows, _ = rank(
        'What options does the company offer at the end of a lease?',
        'We have one billion in assets whose value is measured at the end of the lease term.',
        'The customer has the option to extend at the end of the lease term.',
    )
    assert rows[0]['node_id'] == '1'


def test_named_gross_margin_preserves_the_whole_product_name():
    rows, _ = rank(
        'What did Aster Cloud gross margin fall to, and what partly offset the pressure?',
        'Aster Productivity Cloud gross margin declined to 44%, offset by efficiency gains.',
        'Aster Cloud gross margin declined to 59%, offset by efficiency gains.',
    )
    assert rows[0]['node_id'] == '1'


def test_heading_binds_separate_guidance_ranges_to_the_requested_year():
    req = request('FY2027 稀释每股收益增长和营业利润率的指引区间各是多少？')
    text = ('We expect diluted EPS growth to be in the range of 12% to 14%. '
            'Operating profit margin is expected in the range of 10% to 11%.')
    rows = [
        dict(node_id='earlier', content=text, embedding_context='Issuer filing\nFiscal 2026 Outlook'),
        dict(node_id='asked', content=text, embedding_context='Issuer filing\nFiscal 2027 Outlook'),
    ]
    ranked, receipt = reorder_evidence(rows, req, query_terms(req))
    assert ranked[0]['node_id'] == 'asked'
    assert receipt['heading_evidence_promoted'] == 'asked'


def test_both_accounting_bases_need_to_be_under_the_same_operating_margin_label():
    req = request('What were the GAAP and non-GAAP operating margins for the third quarter?')
    heading = 'Issuer filing\nThird Quarter Financial Results'
    full = '• Operating profit margins:\n◦ GAAP of 11%.\n◦ Non-GAAP of 16%.'
    rows = [
        dict(node_id='earlier', embedding_context='Issuer filing\nSecond Quarter Financial Results', content=full),
        dict(node_id='mixed', embedding_context=heading, content=
             '• Operating profit margins:\n◦ GAAP of 11%.\n• Gross margins:\n◦ Non-GAAP of 44%.'),
        dict(node_id='both', embedding_context=heading, content=full),
    ]
    ranked, receipt = reorder_evidence(rows, req, query_terms(req))
    assert ranked[0]['node_id'] == 'both'
    assert receipt['heading_evidence_promoted'] == 'both'


def test_prepayment_amount_working_capital_and_cumulative_loss_cannot_win_for_quarter_loss():
    rows, _ = rank(
        'What loss did the company recognize from debt prepayments in the third quarter, excluding the nine-month total?',
        'The third quarter and fourth quarter each contain 13 weeks.',
        'Cash used for debt prepayments was $315 million in the third quarter.',
        'In connection with prepayments, debt losses were $95 million for nine months.',
        'In connection with prepayments, we recognized losses of $20 million for the third quarter.',
    )
    assert rows[0]['node_id'] == '3'


def test_scoped_hybrid_uses_explicit_mode_with_translated_query_and_keeps_legacy_default(monkeypatch):
    from sec_agent.research_foundation.organization_source_navigation import OrganizationSourceNavigation
    from sec_agent.research_foundation.organization_source_request import OrganizationSourceRequest

    monkeypatch.setenv('FINSIGHT_ORGANIZATION_DEFAULT_RETRIEVAL', 'hybrid')
    navigation = OrganizationSourceNavigation(None, workbench_url='https://workbench.example.test')
    monkeypatch.setattr(navigation, '_navigate_ready', lambda req: req)
    args = dict(source_space='organization', operation='search', query='经营现金流',
                organization_filter={'issuer_id': '101'}, organization_lexical_query='operating cash flow')
    req = OrganizationSourceRequest(**args, organization_retrieval_mode='hybrid')
    observed = navigation.navigate(req.model_dump())
    assert (observed.organization_retrieval_mode, observed.query, observed.organization_lexical_query) == (
        'hybrid', '经营现金流', 'operating cash flow')
    assert 'organization_retrieval_mode' in OrganizationSourceRequest.model_json_schema()['properties']
    assert navigation.navigate(args).organization_retrieval_mode == 'bm25'


def test_scoped_hybrid_reserves_lexical_candidates_in_the_existing_budget():
    from retrieval.candidate_policy import SCOPED_LEXICAL_POLICY, candidate_limits
    from retrieval.source_window_candidates import expand_candidates

    assert candidate_limits()['lexical'] == 12
    for graph in (False, True):
        limits = candidate_limits(has_graph=graph, lexical_policy=SCOPED_LEXICAL_POLICY)
        assert limits['lexical'] == 24 and sum(limits.values()) == 48
    ordered = list(range(48))
    seeds = ordered[:6]
    documents = dict.fromkeys(range(60), 'doc')
    neighbors = {seed: [48 + seed * 2, 49 + seed * 2] for seed in seeds}
    lexical = ordered[24:]
    selected, receipt = expand_candidates(ordered, seeds, neighbors, documents, protected=lexical)
    assert set(lexical) <= set(selected)
    assert len(selected) == 48
    assert all({link['seed'], link['neighbor']} <= set(selected) for link in receipt['links'])
