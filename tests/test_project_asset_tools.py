import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage, SystemMessage
from langchain_core.tools import ToolException

from test_financial_register import d, save, assumption, formula, cat, post, ref
from sec_agent.agent_runtime.project_asset_tools import project_tools, Search, Read
from sec_agent.agent_runtime.conversation_tools import conversation_tools, calculator_observations
from sec_agent.research_foundation.source_bound_calculator import parse_calculation, sources_from_receipts


def tools(d, **overrides):
    meta = dict(d.n.rows[d.chat]["metadata"], **overrides)
    grants = asyncio.run(project_tools(d.sdk, d.store, d.chat, meta, "trial", None))
    return {g.tool.name: g.tool for g in grants}


def call(t, request):
    return asyncio.run(t.coroutine(request))


def test_discover_reopen_compute_and_revisions(d):
    a = save(d, assumption("购建", "2300"))
    b = save(d, assumption("现金", "1980"))
    x = save(d, formula(a,b))
    t = tools(d)
    assert not tools(d, exclude_research_history=True)
    assert not tools(d, organization_id="other")
    search, read = t["search_project_assets"], t["read_project_asset"]
    assert "refs" in str(read.args_schema.model_json_schema())
    result, listing = call(search, Search(query="现金", kind="formula"))
    assert "2300" not in result and not listing["source_items"]
    assert not cat(d)["reads"]
    pick = listing["candidates"][0]["ref"]
    assert pick == ref(x,"field")
    raw, artifact = call(read, Read(refs=[pick]))
    assert len(cat(d)["reads"]) == 3
    data = json.loads(raw)["calculation_inputs"]
    assert len(data) == 3 and not data[0]["newer_revision"]
    sid = data[0]["source_id"]
    assert artifact["source_items"][sid]["operands"]["A"]["source_id"] == x["receipt"]["calculation_id"]
    assert artifact["source_items"][sid]["project_input"]["id"] == x["id"]
    from sec_agent.agent_runtime.reader_evidence import chat_action
    msg = asyncio.run(read.ainvoke(dict(type="tool_call", id="actual", name=read.name,
                                        args=dict(request=dict(refs=[pick])))))
    projected = chat_action(msg.model_dump())["project_reads"]
    assert len(projected) == 3
    assert projected[0]["url"] == data[0]["url"]
    assert not chat_action(dict(msg.model_dump(),status="error")).get("project_reads")
    assert msg.artifact["source_items"] == artifact["source_items"]
    assert calculator_observations([SystemMessage(content=raw)]) == {}
    assert not calculator_observations([msg.model_copy(update={"status":"error"})])
    assert not sources_from_receipts([dict(name=search.name, status="success",artifact=artifact)])
    assert not sources_from_receipts([msg.model_dump()])[sid]["numeric_fact_authority"]
    calc = next(g.tool for g in conversation_tools(thread_id=d.chat,attachment_store=d.store)
                if g.tool.name=="calculate_research_metric")
    request = parse_calculation(dict(expression="A+B",operands=dict(A=dict(source_id=sid),
        B=dict(source_id=data[2]["source_id"])),result_unit="亿美元",rationale="还原支出"))
    with pytest.raises(ToolException):
        calc.func(request,SimpleNamespace(state={"messages":[]}))
    assert calc.func(request, SimpleNamespace(state={"messages":[msg]}))[1]["value_decimal"]=="2300"
    save(d, dict(assumption("现金","2100",id=b["id"],revision=1),reason="回款加快"))
    previous = call(read,Read(refs=[pick]))[1]["calculation_inputs"][0]
    assert previous["newer_revision"] == 2 and previous["value"]=="320"
    assert call(search,Search(kind="formula"))[1]["candidates"][0]["ref"]["revision"]==2


def test_paging_and_topic_read(d):
    for i in range(3):
        save(d, assumption(f"Alphabet 支出 {i}",str(i)))
    q = post(d,"questions",title="扩建何时放缓")
    t = tools(d)
    search, read = t["search_project_assets"], t["read_project_asset"]
    first = call(search, Search(query="GOOG",limit=2))[1]
    assert first["next_offset"]==2
    assert len(call(search, Search(query="谷歌",offset=2))[1]["candidates"])==1
    assert "扩建何时放缓" in call(read, Read(refs=[ref(q,"question")]))[0]
    with pytest.raises(ToolException):
        call(read, Read(refs=[dict(ref(q,"question"), revision=999)]))


def test_short_forecast_query_keeps_registered_case_and_scenario_without_preloading(d):
    from test_research_desk import params

    for i in range(7):
        post(d, "questions", title=f"上游预算 2027 交货 {i}")
    lhs = save(d, assumption("上游预计支出", "82"))
    rhs = save(d, assumption("上游现金", "75"))
    total = save(d, formula(lhs, rhs, "上游预算缺口"))
    model = post(d, "models", **dict(params(), period="FY2027", title="上游预算试算"))
    t = tools(d)
    first = call(t["search_project_assets"], Search(query="2027", limit=5))[1]
    by_type = first["by_type_1_based"]
    assert {"formula", "model", "assumption", "question"} <= set(by_type)
    for lane, entry in (("model", model), ("formula", total)):
        hit = first["candidates"][by_type[lane][0]-1]
        assert hit["ref"]["id"] == entry["id"]
        assert not {"value", "parameters", "text", "same_version"}.intersection(hit)
    assert not cat(d)["reads"]
    readback = call(t["read_project_asset"], Read(refs=[ref(model,"model")]))[1]
    pair = readback["items"][0]["same_version"]
    assert pair["id"] == model["id"] and pair["revision"] == 1 and pair["unit"] == "USD"
    assert pair["base"] == {"period":"FY26", "net":"50"}
    assert pair["target"]["period"] == "FY2027"
    from decimal import Decimal
    assert Decimal(pair["target"]["net"]) == 45 and Decimal(pair["change"]) == -5
    assert not cat(d)["reads"]


def test_relative_budget_query_preserves_company_and_anchors_to_research_date():
    from datetime import date
    from sec_agent.agent_runtime.project_asset_tools import rank_query, target_years

    anchor = date(2031, 12, 31)
    query = "谷歌明年扩建的钱够不够，之前为什么没谈拢？"
    rank = rank_query(query, anchor)
    best = rank("Alphabet FY2032 资本开支与预算分歧", None)
    assert target_years(query, anchor) == {"2032"}
    assert best > rank("Amazon FY2032 资本开支与预算分歧", None)
    assert best > rank("GOOGL FY2031 资本开支与预算分歧", None)
    assert best > rank("Google FY2032 人事", None)
    assert rank("Amazon FY2032 资本开支与预算分歧", None) == 0
    assert rank("Amazon 与 Google 预算比较", None) > 0
    assert rank("明年资本开支", None) > 0


def test_project_history_month_breaks_ties_only_for_relevant_questions():
    from datetime import date
    from sec_agent.agent_runtime.project_asset_tools import rank_query

    query = rank_query("我三个月前问过的现金压力", date(2032, 1, 31))
    assert query("现金压力", "2031-10-02") > query("现金压力", "2031-12-20")
    assert query("人事", "2031-10-02") == 0
    assert query("现金压力", "2031-10-01") == query("现金压力", "2031-10-31")
    assert query("现金压力", "bad") == query("现金压力", "")
    ordinary = rank_query("3个月前的现金压力", date(2032, 1, 31))
    assert ordinary("现金压力", "2031-10-02") == ordinary("现金压力", "2031-12-20")
    short = rank_query("我上个月提过的现金", date(2032, 1, 31))
    assert short("现金", "2031-12-04") > short("现金", "2032-01-02")
    assert rank_query("", date.today())("other", None) == 1


def test_topic_recall_ranks_same_month_and_preserves_issuer():
    from datetime import date
    from sec_agent.agent_runtime.project_asset_tools import rank_query

    for question, title in [
        ("客户拖欠多久", "应收账款"), ("员工期权", "股份支付"),
        ("没起租的园区", "租赁承诺"), ("卖掉旧设备", "设备处置"),
        ("几家买家", "客户集中度"), ("备货太多", "库存周转"),
        ("RPO", "在手订单"), ("买回股票", "share repurchases"),
    ]:
        rank = rank_query("三个月前我问过微软" + question, date(2030, 3, 1))
        assert rank("Microsoft " + title, "2029-12-06") > rank("Microsoft 税率", "2029-12-18")
        assert rank("Microsoft " + title, "") > rank("Alphabet " + title, "")
        assert rank("纯人事", "2029-12-03") == 0
    unsupported = rank_query("我二十个月前问过备货", date(2030, 3, 1))
    assert unsupported("存货", "2029-05-09") == unsupported("存货", "2029-02-01")
