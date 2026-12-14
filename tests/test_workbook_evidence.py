"""Answer pointers come from immutable tool results, not text in the prompt."""
import json
from uuid import uuid4

from apps.workbench.backend.application.workbook_evidence import attach_workbooks


def sample():
    pid, key = str(uuid4()), str(uuid4())
    req = dict(sheet="Cash", id=key, revision=3, periods=7)
    call = dict(name="diagnose_model_workbook", id="call", args={"request":req})
    data = dict(original=dict(id=key, kind="entry", version="3", digest="a"*64, title="Example"),
                sheet="Cash",url="https://example.invalid/private",
                diagnosis=dict(periods=["2025","2026"], actual="H5",
                               models=[dict(start="H7",end="I7",label="G",mae="5313.68",rmse="8800.70")]))
    raw = [dict(type="human"),dict(type="ai",tool_calls=[call]),
           dict(type="tool", name=call["name"], tool_call_id="call",content=json.dumps(data)),
           dict(type="ai", id="draft"),dict(type="ai",id="answer")]
    return pid,raw,req


def read(pid,raw,**meta):
    replies = [dict(id="answer",final_answer=True),dict(id="draft",final_answer=False)]
    metadata = dict(workbook_scope=dict(project=pid))
    attach_workbooks(raw,replies,metadata | meta,pid)
    assert "workbooks" not in replies[1]
    return replies[0].get("workbooks",[])


def test_bound_to_exact_call_and_version():
    pid,raw,req = sample()
    link, = read(pid,raw)
    assert link["id"]==req["id"] and link["revision"]==3 and link["sheet"]=="Cash"
    assert link["segments"][0]["metrics"]["mae"]=="5313.68"
    assert "example.invalid" not in json.dumps(link)
    assert not read(pid,raw,exclude_research_history=True)
    assert not read(pid,raw,workbook_scope={"project":str(uuid4())})
    req["revision"]=4
    assert not read(pid,raw)


def test_do_not_guess_failed_duplicate_or_prior_calls():
    pid,raw,_ = sample()
    assert not read(pid,raw[:3]+[dict(type="human"),raw[-1]])
    assert not read(pid,[raw[1]]+raw)
    assert not read(pid,[raw[0],raw[2],raw[-1]])
    raw[2]["status"]="error"
    assert not read(pid,raw)
    raw[2].update(status="success",content="not a receipt")
    assert not read(pid,raw)


def test_pair_points_to_actual_and_both_forecasts():
    pid, raw, _ = sample()
    data = json.loads(raw[2]["content"])
    data["diagnosis"].update(orientation="across", paired_trials=[
        dict(name="G", original="H7–I7", revised="H9–I9",
             worst_revised=dict(period="2026", increase="672.5"))])
    raw[2]["content"] = json.dumps(data)
    book, = read(pid, raw)
    pair = [s for s in book["segments"] if "comparison" in s]
    assert [s["start"] for s in pair] == ["H7", "H9"]
    assert pair[0]["comparison"] == dict(original="H7–I7", revised="H9–I9", index=1,
                                          actual="H5", vertical=False)
    assert pair[1]["metrics"]["increase"] == "672.5"
    data["original"]["digest"] = "missing"
    raw[2]["content"] = json.dumps(data)
    assert not read(pid, raw)
