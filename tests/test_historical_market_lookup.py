import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from sec_agent.agent_runtime.conversation_web import public_web_tool
from sec_agent.agent_runtime.financial_query_routing import financial_lookup
from sec_agent.agent_runtime import historical_market_lookup
from sec_agent.agent_runtime.historical_market_lookup import _collateral, _duration, _request


BND = """Vanguard® Vanguard Total Bond Market ETF | BND
As of December 31, 2025
Aggregate Float Adjusted Index
Average duration 5 5.7 years 5.9 years
"""
AGG = """AGG
iShares Core U.S. Aggregate Bond ETF
Fact Sheet as of September 30, 2026
Effective Duration : 5.71 yrs
"""
COLLATERAL = """华安添顺债券型证券投资基金2025年中期报告
银行间市场债券正回购 截至本报告期末2025 年 06 月 30 日止
债券代码 债券名称 回购到期日 期末估值单
价 数量（张） 期末估值总额
2500001 25 超长特别国债01 2025 年7月1 日 101.72 100,000 10,172,245.90
2500002 25 超长特别国债02 2025 年7月1 日 100.77 326,000 32,852,373.88
6.4.12.3.2 交易所市场债券正回购
2500003 25 超长特别国债03 2025 年7月1 日 102.50 100,000 10,250,000
"""


def test_fund_identity_as_of_and_measure():
    expected = date(2025, 12, 31)
    assert _duration(BND, "BND", expected, "average_duration")["value"] == "5.7"
    assert _duration(BND, "BND", expected, "average_duration")["benchmark_average_duration_years"] == "5.9"
    assert _duration(BND, "BND", date(2025, 12, 30), None) is None
    assert _duration(BND, "BND", expected, "effective_duration") is None
    assert _duration(AGG, "AGG", date(2026, 9, 30), "effective_duration")["value"] == "5.71"
    assert _duration(AGG, "IUSB", date(2026, 9, 30), None) is None
    assert _request("What was DNS retry duration on 2025-12-31?", {expected}) is None
    assert _request("LQD ETF effective duration on 2025-12-31?", {expected}) == ("fund_duration", "LQD", expected)


def test_collateral_period_is_not_the_repo_maturity_or_exchange():
    day = date(2025, 6, 30)
    assert _collateral(COLLATERAL, "2500001", day)[1] == "101.72"
    assert _collateral(COLLATERAL, "2500002", day)[1] == "100.77"
    assert _collateral(COLLATERAL, "2500001", date(2025, 7, 1)) is None
    assert _collateral(COLLATERAL, "2500003", day) is None


class _FixtureReader:
    def __init__(self, original, url):
        self.original = original
        self.url = url

    async def __call__(self, *, request, run_scope, branch_id):
        item = {"document_id": "WEB::fixture", "source_url": self.url}
        if request.operation == "read":
            item.update({"result_state": "source_bound_passage", "passage": self.original,
                         "source_locator": {"pdf_window": {"first_page": 1}, "capture_receipt_digest":"source"},
                         "passage_id": "PASSAGE::fixture"})
        return SimpleNamespace(items=(item,), total_matches=1, execution_receipt=None,
                               source_snapshot_sha256="fixture")


def test_original_bond_question_returns_separate_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(historical_market_lookup, "_COLLATERAL_REPORTS", {})
    async def quote(**kwargs):
        assert kwargs["parameters"] == {"symbol": "sh019775"}
        return "", {"status": "ok", "result": {"rows": [{"date": "2025-06-30", "close": 101.301}]}}
    grant = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest="b7"*32, cache_root=tmp_path,
        reader=_FixtureReader(COLLATERAL, "https://www.huaan.com.cn/example.pdf"),
        financial_source_lookup=financial_lookup(None, None, SimpleNamespace(coroutine=quote)))
    _, receipt = asyncio.run(grant.tool.coroutine(operation="search",
        query="中国债券信息网 中债 2500001 银行间债券 2025年6月30日 成交价或中债估值"))
    assert receipt["status"] == "partial_reference" and receipt["web_search_performed"]
    assert receipt["exchange_close"]["value"] == 101.301
    assert receipt["fund_disclosed_valuation"]["value"] == "101.72"
    assert receipt["interbank_trade"]["value"] is None and receipt["official_chinabond_valuation"]["value"] is None


def test_original_question_resolves_archive_in_one_tool_call(tmp_path, monkeypatch):
    monkeypatch.setattr(historical_market_lookup, "_FUND_ARCHIVE", {})
    monkeypatch.setattr(historical_market_lookup, "_PUBLISHER_FACTSHEETS", {})
    grant = public_web_tool(thread_id=str(uuid4()), run_id=str(uuid4()), method_digest="b7"*32, cache_root=tmp_path,
        reader=_FixtureReader(BND, "https://naganosec.co.jp/bnd.pdf"),
        financial_source_lookup=financial_lookup(None, None, None))
    _, receipt = asyncio.run(grant.tool.coroutine(operation="search",
        query="What was the average duration of the Vanguard Total Bond Market ETF BND on 2025-12-31?"))
    assert receipt["status"] == "ok" and receipt["web_search_performed"]
    assert receipt["items"][0]["value"] == "5.7"
