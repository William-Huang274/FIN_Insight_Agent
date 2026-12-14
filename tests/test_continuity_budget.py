"""Exercise request pricing, disclosure of partial retrieval and legacy read identity."""
import asyncio

from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from sec_agent.agent_runtime import model_choices as mc, conversation_progress as progress
from sec_agent.agent_runtime import model_dispatch_guard as dispatch
from sec_agent.agent_runtime import personal_history, related_research as related, sponsored_sources
from sec_agent.research_foundation.history_discovery import reading_priority

PRICE = dict(model='deepseek-flash', currency='CNY', version='test',
             input_hit=40000, input_miss=2000000, output=8000000)


def test_wire_reserve_and_planning_after_compression(monkeypatch):
    from sec_agent.adapters import model_controls
    assert mc.text_admission(PRICE, 5250000) == 655360
    small = dict(messages=[dict(role='user',content='财报')], max_tokens=32768)
    big = dict(small, tools=[dict(description='数'*90000)])
    cost = mc.text_reservation(PRICE, small)
    assert cost['reservation_micros'] == cost['input_allowance_tokens']*2 + 32768*8
    assert 260000 < cost['reservation_micros'] < 300000
    assert mc.text_reservation(PRICE,big)['reservation_micros'] > 800000
    assert mc.text_reservation(PRICE,dict(type='image_url'))['reservation_micros'] == 5242880
    assert mc.text_reservation(dict(PRICE,input_miss=9000000,output=27000000),small)['reservation_micros'] > 880000
    guard = NS(prices=dispatch.TokenPrices(**PRICE),sponsored_usage=dict(member='a',thread='t'),
               delivery=False, store=None, owner='a', budget='b', reserved=5250000,
               last_reservation=2200000,wire_payload=lambda r:r)
    free=8000000
    monkeypatch.setattr(model_controls,'snapshot',lambda *a:NS(scope=lambda **kw:dict(available_micros=free)))
    assert not progress.writing_margin(guard,big)
    free=1000000
    assert progress.writing_margin(guard,big)
    view = progress.delivery_plan(guard,big)
    assert view.required == 2 * mc.text_reservation(PRICE,big)['reservation_micros']
    assert view.available == 1000000 and '当前可用 1 CNY' in view.shortfall()
    assert '尚未向模型发送' in view.shortfall()
    assert '数数数' not in view.shortfall()
    assert not progress.writing_margin(guard,small)
    free=655359
    assert progress.writing_margin(guard,small)


def test_actual_guard_reserves_wire_and_preserves_old_identity(monkeypatch):
    from sec_agent.agent_runtime import deepseek_structured_agents as ds
    class Model:
        max_retries=0
        openai_api_base='offline'
        def _get_request_payload(self,messages,**settings):
            return dict(settings,messages=messages,model=PRICE['model'],max_tokens=32768)
    monkeypatch.setattr(ds,'ReasoningPreservingChatDeepSeek',Model)
    monkeypatch.setattr(dispatch,'get_config',lambda:dict(configurable=dict(thread_id='t',__pregel_task_id='x')))
    calls=[]
    def reserve(o,b,k,f,n,p,**kw):
        calls.append((f,n,p))
        return dict(call_id='one')
    saved=None
    store=NS(lookup=lambda *a:saved,reserve=reserve)
    guard=dispatch.ModelDispatchGuard(store,owner='o',budget='b',prices=dispatch.TokenPrices(**PRICE),
        reservation_micros=5250000,reservation_basis='old',sponsored_usage=dict(member='a',thread='t'))
    req=NS(model=Model(),messages=['text'],model_settings={},system_message=None,tools=[],
           tool_choice=None,response_format=None)
    def prepare():
        guard.prepare(req,actor='conversation',basis=NS(model_dump=lambda **kw:{}),profile=NS(model=PRICE['model']))
    prepare()
    assert calls[0][1]==calls[0][2]['reservation_micros']<300000
    saved=dict(basis=calls[0][2])
    prepare()
    assert calls[0]==calls[1]
    saved=dict(basis=dict(reservation_basis='old'))
    prepare()
    assert calls[-1][1]==5250000 and calls[-1][2]['reservation_basis']=='old'


def test_rank_weak_work_below_relevant_evidence_without_excluding_it():
    def score(body,local=True,**kw):
        info=dict(kind='project_turn',title='Alpha',**kw)
        return reading_priority(info,body,local=local)
    assert score('|待填|待填|待填|待填|') < score('ordinary',False)
    assert score('1.5% 2.0% https://example.org') > score('ordinary') > score('ordinary',False)
    assert score('ordinary',reader_decision=dict(tracking=True)) > score('ordinary')
    assert score('ordinary',has_answer=False)<0


def test_independent_lane_survives_but_required_authority_still_blocks(tmp_path,monkeypatch):
    from sec_agent.research_foundation import project_asset_access as permissions
    tid=str(uuid4())
    scope=dict(owner_id='a',thread_id=tid)
    async def personal(req,**kw):
        item=dict(reference='p.x',version=1,sha256='d',characters=4,read_offset=0)
        if req['operation']=='read':
            item.update(text='read',offset=0,end_offset=4)
        return dict(items=[item],warnings=[])
    async def broken(req,**kw):
        raise ValueError('private details must not escape')
    monkeypatch.setattr(personal_history,'query_history',personal)
    monkeypatch.setattr(sponsored_sources,'project_history',broken)
    def get():
        return asyncio.run(related.discover('research',sdk=None,owner_id='a',thread_id=tid,
                                            root=tmp_path,scope=scope,open_first=True))
    result=get()
    assert result['items'][0]['text']=='read'
    assert result['coverage'][1]['warnings']==['history_discover_unavailable']
    assert 'private details' not in str(result)
    # Reverse the outage. Discard even a matching private title if its
    # fixed-version read fails, and return only independently readable work.
    async def stale(req, **kw):
        if req['operation'] == 'read':
            raise OSError('hidden location')
        hit = await personal(req, **kw)
        hit['items'][0]['title'] = 'inaccessible title'
        return hit

    monkeypatch.setattr(personal_history, 'query_history', stale)
    monkeypatch.setattr(sponsored_sources, 'project_history', personal)
    partial = get()
    assert partial['coverage'][0]['warnings'] == ['history_read_unavailable']
    assert [i['history_kind'] for i in partial['items']] == ['project']
    assert 'inaccessible title' not in str(partial) and 'hidden location' not in str(partial)

    monkeypatch.setattr(sponsored_sources, 'project_history', broken)
    with pytest.raises(related.HistoryUnavailable):
        get()

    async def denied(req, **kw):
        raise ValueError('personal_history_access_denied')

    monkeypatch.setattr(personal_history, 'query_history', denied)
    monkeypatch.setattr(sponsored_sources, 'project_history', personal)
    with pytest.raises(ValueError, match='personal_history_access_denied'):
        get()

    monkeypatch.setattr(personal_history, 'query_history', personal)
    monkeypatch.setattr(sponsored_sources, 'project_history', broken)
    def revoked(*args):
        raise ValueError('revoked')
    monkeypatch.setattr(permissions,'require_task_assets',revoked)
    with pytest.raises(ValueError,match='revoked'):get()


def test_missing_additive_method_is_not_inserted_into_signed_history():
    from sec_agent.agent_runtime.studio_configuration import StudioConfiguration, ROLE_METHODS, METHODS
    row=dict(title='Legacy',methods={k:'existing' for k in METHODS if k!='cross_period'},bindings=ROLE_METHODS)
    old=StudioConfiguration.model_validate(row)
    before=old.digest
    assert old.method('cross_period')['origin']=='packaged_additive_method'
    assert old.digest==before and 'cross_period' not in old.methods
    with pytest.raises(ValueError):
        StudioConfiguration.model_validate(dict(row,methods={}))


def test_discovery_keeps_weak_rows_addressable_after_substantive_matches():
    from sec_agent.research_foundation.history_discovery import diversify
    rows = [dict(reference=str(i), title=str(i), kind='project_report',
                 matched_requested_metric=metric, reading_signals=signals)
            for i, (metric, signals) in enumerate([
                (True, ['limited_content']), (True, ['trial']), (True, ['source_locators']),
                (False, ['same_project', 'reader_mark'])])]
    result = diversify(rows, lambda x: x, score=lambda x: 100-int(x['reference']))
    assert [r['reference'] for r in result] == ['2','1','3','0']


def test_bad_caps_cannot_lower_a_hold():
    for args in [dict(max_tokens=0), dict(max_tokens=True),
                 dict(max_tokens=1,max_completion_tokens=2000)]:
        with pytest.raises(ValueError):
            mc.text_reservation(PRICE,args)


@pytest.mark.parametrize('query, original', [
    ('资本开支', '现金购建额'),
    ('capex', '购建固定资产支付的现金'),
    ('资本支出', 'Purchases of property and equipment'),
    ('经营现金', 'Net cash provided by operating activities'),
    ('operating cash flow', '经营活动产生的现金流量净额'),
])
def test_cash_statement_language_is_a_reading_lead_only(query, original):
    from sec_agent.research_foundation.history_discovery import Discovery
    search = Discovery(NS(query='Orchid ' + query, aliases=['Orchid']))
    item = dict(kind='project_selection', title='Orchid')
    assert search.match(item, original) and item['matched_requested_metric']
    assert search.match(dict(kind='project_selection', title='Other'), original) is None
    assert 'value' not in item
