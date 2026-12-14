"""Workbook grants, readbacks and paired tests without any provider calls."""
from pathlib import Path
import shutil
from uuid import uuid4

import pytest
from fastapi import HTTPException
from langchain_core.tools import ToolException

from apps.workbench.backend.api.v1.conversations import ConversationMessage, set_history_scope
from sec_agent.agent_runtime.workbook_tools import FindBooks, InspectBook, Trial
from sec_agent.research_foundation import analyst_workspace as aw
from sec_agent.research_foundation.project_library import ProjectLibrary
from test_project_asset_tools import tools, call
from test_research_desk import d, OWNER


def example(d, tmp_path):
    store = aw.AnalystWorkspace(ProjectLibrary(tmp_path/"project-library"))
    cells = {"A2":dict(kind="input",raw="Actual",literal=True)}
    for i,col in enumerate("BCDEF"):
        cells[col+"1"] = dict(raw="202"+str(i),kind="input",literal=True)
        cells[col+"2"] = dict(raw=str(20+i),kind="source",source=dict(unit="USD", title="original"))
        if i:
            cells[col+"3"] = dict(raw="=" + chr(ord(col)-1) + "2", kind="formula")
    sheet = dict(name="Amazon",id="test",cells=cells,rows=80,cols=20,widths={},heights={},charts=[],scenarios=[])
    book = dict(format="finsight.sheet.v1",active="test",sheets=[sheet])
    row = store.save(OWNER,d.pid,aw.Edit(id=uuid4(),base=0,card=dict(title="扩建",kind="sheet"),data=book))
    return store,row


def test_workbook_access_is_explicit_and_scoped(d, tmp_path):
    store,row=example(d,tmp_path)
    with pytest.raises(HTTPException):
        set_history_scope({},ConversationMessage(message="test",workbook_access=True,
                          personal_project_id=d.pid,exclude_research_history=True))
    meta={}
    set_history_scope(meta,ConversationMessage(message="test",workbook_access=True,personal_project_id=d.pid))
    name="find_model_workbooks"
    assert name not in tools(d)
    assert name not in tools(d,**meta,exclude_research_history=True)
    assert name not in tools(d,workbook_scope=dict(project=d.other,before="2099"))
    grant=tools(d,**meta)
    _,result=call(grant[name],FindBooks(query="AMZN"))
    assert [v["id"] for v in result["workbooks"]]==[row["id"]]
    store.save(OWNER,d.pid,aw.Edit(id=row["id"],base=1,card=dict(title="改稿",kind="sheet")))
    with pytest.raises(ToolException):
        call(grant["inspect_model_workbook"],InspectBook(id=row["id"],revision=1,sheet="Amazon"))


@pytest.mark.parametrize("cycle",[True,False])
def test_workbook_fork_preserves_head_and_rejects_leaks(d,tmp_path,cycle):
    if not shutil.which("node") or not (Path("apps/workbench/frontend/dist/workbook-runner.cjs")).exists():
        pytest.skip("run npm run build:workbook from the frontend for integration coverage")
    store,row=example(d,tmp_path)
    scope=dict(project=d.pid,before="2099-01-01")
    grant=tools(d,workbook_scope=scope,cycle_catalog=scope if cycle else None)
    _,found=call(grant["find_model_workbooks"],FindBooks(query="Amazon"))
    hit=found["workbooks"][0]
    ref=dict(id=hit["id"],revision=hit["revision"],sheet=hit["sheets"][0])
    _,seen=call(grant["inspect_model_workbook"],InspectBook(**ref,cells=["D3"]))
    assert seen["cells"][0]["formula"]=="=C2"
    params=dict(**ref,start="D3",end="F3",period="D1",actual="D2",unit="USD",reason="两期平均")
    test=grant["backtest_model_copy"]
    for bad in ("=D2","=E2","=B12+C2","=D3","=25"):
        with pytest.raises(ToolException):
            call(test,Trial(**params,replacement=bad))
    req=Trial(**params,replacement="=AVERAGE(B2:C2)")
    _,a=call(test,req)
    _,b=call(test,req)
    assert a["copy"]==b["copy"]
    assert hit["url"]==a["url"] and hit["url"].endswith("section=source&id=entry%2F"+ref["id"]+"%2F1")
    assert a["copy"]["url"].endswith("section=source&id=entry%2F"+a["copy"]["id"]+"%2F1")
    assert a["baseline"]["mae"]=="1" and a["proposed"]["mae"]=="1.5"
    assert store.read(OWNER,d.pid,ref["id"])["digest"]==row["digest"]
    copy=store.read(OWNER,d.pid,a["copy"]["id"])
    assert copy["state"]=="review" and copy["sources"][0]["digest"]==row["digest"]
    assert copy["data"]["sheets"][0]["cells"]["F3"]["raw"]=="=AVERAGE(D2:E2)"
    assert len(store.index(OWNER,d.pid)["items"])==2
    from sec_agent.agent_runtime.workbook_tools import DiagnoseBook
    assert a['counts']==dict(improved=0,worse=3,tied=0)
    def prior():
        _,result=call(grant["diagnose_model_workbook"],DiagnoseBook(**ref,periods=3))
        return result["prior_trials"]
    assert prior()[0]["decision"]=="review" and prior()[0]["counts"]==a["counts"]
    card={k:copy[k] for k in aw.Card.model_fields}
    card.update(state="rejected",next_check="再观察一期")
    store.save(OWNER,d.pid,aw.Edit(id=copy["id"],base=1,card=card,action="review",reason="偏差扩大"))
    # An existing conversation must not silently inherit the changed decision.
    with pytest.raises(ToolException):
        prior()
    from sec_agent.agent_runtime.workbook_tools import prior_trials
    from types import SimpleNamespace
    ctx=SimpleNamespace(lib=ProjectLibrary(tmp_path/"project-library"),owner=OWNER,pid=d.pid)
    def latest():
        return prior_trials(ctx,d.chat,"2099-01-01",a["original"],"Amazon")
    assert latest()[0]["review"]=="偏差扩大" and latest()[0]["next_check"]=="再观察一期"
    assert latest()[0]["decision"]=="rejected"
    assert not prior_trials(ctx,d.chat,"2099-01-01",a["original"],"unrelated")
    card.update(archived=True)
    store.save(OWNER,d.pid,aw.Edit(id=copy["id"],base=2,card=card,action="organize"))
    assert not latest()


def test_workbook_fits_remaining_budget_without_extending_it():
    from types import SimpleNamespace
    from langchain_core.messages import ToolMessage, HumanMessage, SystemMessage, AIMessage
    from sec_agent.agent_runtime.conversation_agent import ConversationDeliveryMiddleware, workbook_budget_view
    from test_chat_delivery_budget import Request
    names=['find_model_workbooks','inspect_model_workbook','backtest_model_copy','external']
    selected=[SimpleNamespace(name=n) for n in names]
    history=[HumanMessage(content="检验原表"),AIMessage(content="",tool_calls=[dict(name=names[1],args={},id='t')]),
             ToolMessage(name=names[1],content='{}',tool_call_id='t')]
    req=Request(model=None,state=dict(messages=history),messages=history,tools=selected,system_message=SystemMessage(content="scope"))
    m=ConversationDeliveryMiddleware(8)
    m.progress_enabled=True
    m.notify=lambda _: None
    m.request_margin=lambda r: len(r.tools)>3
    assert m.request_for_delivery(req).tools==selected[:3]
    assert len(req.tools)==4
    fresh=[HumanMessage(content="请复验项目里原来的工作簿")]
    assert m.request_for_delivery(req.override(state=dict(messages=fresh),messages=fresh)).tools==selected[:3]
    m.request_margin=lambda r: True
    stopped=m.request_for_delivery(req)
    assert not stopped.tools and 'budget' in stopped.system_message.text
    assert workbook_budget_view(req.override(tools=selected[1:])) is None
    assert workbook_budget_view(req.override(state=dict(messages=history+[HumanMessage(content="other")]))) is None


def test_compact_view_is_versioned_and_preserves_cells():
    import json
    from langchain_core.messages import ToolMessage
    from sec_agent.agent_runtime.conversation_agent import compact_workbook_reads
    cells=[dict(cell=f"B{i}",kind="formula",value=str(i),formula=f"=A{i}",dependencies=[f"sheet!A{i}"],
                dependency_count=1,note="test",source=dict(period="2025",unit="USD")) for i in range(1,10)]
    def read(ver):
        obj=dict(original=dict(kind="entry",digest="hash",version=ver,id="abc"),sheet="sheet",
                 first_column=[],first_row=[],scenarios=[],extent="B9",cells=cells)
        return ToolMessage(name="inspect_model_workbook",content=json.dumps(obj),tool_call_id=str(uuid4()))
    msgs=[read("1"),read("1"),read("2"),read("2").model_copy(update={"content":"error"})]
    out=compact_workbook_reads(msgs)
    assert out[-1] is msgs[-1] and out[0].tool_call_id==msgs[0].tool_call_id
    assert "first_row" in json.loads(out[2].content) and "first_row" not in json.loads(out[1].content)
    assert json.loads(out[1].content)["cells"][0]==["B1","formula","1","=A1",{"period":"2025","unit":"USD"},"test"]
    assert json.loads(msgs[1].content)["cells"]==cells


@pytest.mark.parametrize('vertical',[True,False])
def test_diagnosis_tracks_error_direction_sources_and_excludes_nowcasts(d,tmp_path,vertical):
    if not shutil.which("node") or not Path("apps/workbench/frontend/dist/workbook-runner.cjs").exists():
        pytest.skip("build workbook runner for integration coverage")
    from sec_agent.agent_runtime.workbook_tools import DiagnoseBook
    store,row=example(d,tmp_path)
    book=store.read(OWNER,d.pid,row['id'])['data']
    cells=book['sheets'][0]['cells']
    for i,label in enumerate(('Period','Actual','Lag','Scenario','Trend')):
        cells[f'A{i+1}']=dict(kind='input',literal=True,raw=label)
    for col in "BCDEF":
        cells[col+'4']=dict(kind='formula',raw='='+col+'2*2')
        cells[col+'5']=dict(kind='formula',raw='='+col+'4+1')
    if vertical:
        import re
        def transpose(k):
            return chr(64+int(k[1]))+str(ord(k[0])-64)
        book['sheets'][0]['cells']={transpose(k):dict(v,raw=re.sub('[A-F][1-5]',lambda m:transpose(m[0]),v['raw'])) for k,v in cells.items()}
    store.save(OWNER,d.pid,aw.Edit(id=row['id'],base=1,card=dict(kind='sheet',title='test'),data=book))
    grant=tools(d,workbook_scope=dict(project=d.pid,before="2099"))
    ref=dict(id=row['id'],revision=2,sheet="Amazon",periods=3)
    tool=grant["diagnose_model_workbook"]
    _,receipt=call(tool,DiagnoseBook(**ref))
    diag=receipt["diagnosis"]
    assert diag["periods"]==["2022","2023","2024"]
    assert diag["input_units"]==["USD"]
    assert len(diag["models"])==1 and len(diag["excluded"])==2
    model=diag["models"][0]
    assert model["start"]==("C4" if vertical else "D3")
    assert model["errors"]==["1"]*3 and model["mae"]==model["bias"]==model["rmse"]=="1"
    with pytest.raises(ToolException):
        call(tool,DiagnoseBook(**ref,target_label="missing"))
    assert len(store.index(OWNER,d.pid)['items'])==1


def test_workbook_short_step_changes_actual_deepseek_payload_only():
    from langchain_core.messages import HumanMessage
    from sec_agent.agent_runtime.deepseek_structured_agents import ReasoningPreservingChatDeepSeek
    from sec_agent.agent_runtime.conversation_agent import bounded_workbook_step
    from sec_agent.agent_runtime.model_dispatch_guard import ModelDispatchGuard
    from test_chat_delivery_budget import Request
    model=ReasoningPreservingChatDeepSeek(model='deepseek-v4-flash',api_key='offline',
          max_tokens=32768,max_retries=0,use_responses_api=False)
    req=Request(model=model,model_settings={},tools=[],tool_choice=None,system_message=None,
                messages=[HumanMessage(content='test')])
    limited=bounded_workbook_step(req)
    assert bounded_workbook_step(limited) is None
    for r,n in ((limited,8192),(req,32768)):
        wire=ModelDispatchGuard.wire_payload(r)
        assert [wire[k] for k in ('max_tokens','max_completion_tokens') if k in wire]==[n]
    assert bounded_workbook_step(req.override(model=None)) is None


def test_workbook_summary_is_checked_against_each_quarter():
    from sec_agent.agent_runtime.workbook_tools import check_diagnosis
    def sample(**changes):
        row = dict(_forecasts=["10", "3"], errors=["-3","3"], mae="3", rmse="3", bias="0",
                   worst_period="Q1", worst_forecast="10", worst_error="-3")
        row.update(changes)
        return dict(periods=["Q1", "Q2"], values=["7", "6"], models=[row])
    good = sample()
    check_diagnosis(good)
    assert good["checked"] and "_forecasts" not in good["models"][0]
    for change in (dict(mae="4"), dict(rmse="8"), dict(errors=["3", "-3"]), dict(bias="1"),
                   dict(worst_period="Q2"), dict(_forecasts=["10"]), dict(worst_error="NaN")):
        with pytest.raises(ToolException):
            check_diagnosis(sample(**change))
