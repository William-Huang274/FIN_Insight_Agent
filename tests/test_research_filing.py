import pytest
from test_research_desk import d, OWNER, workbench
from sec_agent.research_foundation import project_work
from sec_agent.research_foundation.project_library import ProjectLibrary
from sec_agent.research_foundation.research_filing import filing, FilingEdit
from sec_agent.research_foundation.research_archive import describe_source


def test_filing_scoped_versioned_and_reversible(d):
    lib = ProjectLibrary(d.store.root.parent / "project-library")
    def save(action, version, **fields):
        return filing(lib, OWNER, d.pid, FilingEdit(action=action, revision=version, **fields))
    save("create", 0, name="云")
    with pytest.raises(project_work.Conflict):
        save("create", 0, name="旧窗口")
    save("file", 1, folder="云", keys=["document/UPLOAD::abc", d.chat+"/paper"], role="scenario")
    moved = save("rename", 2, folder="云", name="算力")
    assert {i["folder"] for i in moved["files"].values()} == {"算力"}
    assert not filing(lib, OWNER, d.other)["files"]
    with pytest.raises(project_work.Unavailable):
        filing(lib, "other", d.pid)
    removed = save("remove", 3, folder="算力")
    assert all(i == {"folder": "", "role": "scenario"} for i in removed["files"].values())


def test_inference_is_not_purpose():
    row = {"title":"exhibit.htm","item":{"passage":"Lease contract"}}
    reason, tags = describe_source(row)
    assert "待确认" in reason and "租赁与交付" in tags
    row["item"]["rationale"] = "核对开工时间"
    assert describe_source(row)[0] == "核对开工时间"


def test_company_names_in_natural_questions():
    from sec_agent.agent_runtime.project_asset_tools import score
    for cn, company in [('谷歌', 'Alphabet'), ('微软', 'MSFT'), ('亚马逊', 'Amazon')]:
        assert score('上次讨论' + cn + '的预算哪里会错', company) > 0
    assert not score('META', 'metadata')


def test_cross_company_query_reopens_matching_model_inputs(d):
    from test_project_asset_tools import tools, call, Search, Read, assumption, formula, save, ref

    issuers = {"微软": "MSFT", "亚马逊": "Amazon", "英伟达": "NVIDIA"}
    saved = {}
    for i, (name, ticker) in enumerate(issuers.items()):
        a = save(d, assumption(ticker + " 购建", str(100 + i)))
        b = save(d, assumption(ticker + " 经营现金", "90"))
        saved[name] = save(d, formula(a, b, ticker + " 现金缺口"))
    api = tools(d)
    for i, name in enumerate(issuers):
        query = Search(query=f"上次讨论{name}的预算哪里会错", kind="formula")
        results = call(api["search_project_assets"], query)[1]["candidates"]
        chosen = results[0]["ref"]
        assert chosen == ref(saved[name], "field")
        read = call(api["read_project_asset"], Read(refs=[chosen]))[1]
        assert read["calculation_inputs"][0]["value"] == str(10 + i)
