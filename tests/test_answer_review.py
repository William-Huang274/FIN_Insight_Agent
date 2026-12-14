import pytest
from fastapi import HTTPException
from apps.workbench.backend.api.v1.research_desk import review_answers, answer_paper, AnswerPaper
from sec_agent.agent_runtime.working_memory import WorkingMemory


def answers():
    return review_answers({"values":{"messages":[
        dict(type="ai",id="stage",content="unreleased",additional_kwargs={"progress_original":True}),
        dict(type="ai",id="ambiguous",content="a"),dict(type="ai",id="ambiguous",content="b"),
        dict(type="ai",id="first",content="💡\n## 相比前次研究\n保留原判断\n## 改判条件\n查回款"),
        dict(type="ai",id="last",content="新的判断"),
        dict(type="human",id="question",content="继续"),
        dict(type="ai",id="tool",content="查资料",tool_calls=[{}]),
    ]}})


def test_public_review():
    rows,pending=answers()
    assert pending and [x["message"] for x in rows]==["first","last"]
    a=rows[0]
    assert [a["text"][x["start"]:x["end"]] for x in a["passages"]]==["## 相比前次研究\n保留原判断\n","## 改判条件\n查回款"]
    assert not rows[-1]["passages"]


def test_protected_copy_and_review(tmp_path):
    def book(t):
        return WorkingMemory(tmp_path/"notes.sqlite",owner="one",workspace=t,actor="conversation")
    memory=book("t")
    (a,b),_=answers()
    def request(x,**kw):
        return AnswerPaper(checkpoint="fixed",message=x["message"],digest=x["digest"],**kw)
    with pytest.raises(HTTPException):
        answer_paper(memory,"t",a,request(b))
    saved=answer_paper(memory,"t",a,request(a))
    key=saved["note_id"]
    first=memory.export_markdown(key,1)["markdown"]
    assert first.startswith(a["text"]) and "checkpoint_id=fixed" in first
    assert memory.save(memory.manifest()[0]["title"],"本人修订",1,user_edit=True)["saved"]
    assert answer_paper(memory,"t",a,request(a))["unchanged"]
    with pytest.raises(HTTPException):
        answer_paper(memory,"t",b,request(b,target=key,base=1))
    body=request(b,target=key,base=2)
    with pytest.raises(HTTPException):
        answer_paper(book("other"),"other",b,body)
    pid=answer_paper(memory,"t",b,body)["proposal_id"]
    assert answer_paper(memory,"t",b,body)["proposal_id"]==pid
    assert memory.export_markdown(key)["markdown"]=="本人修订"
    memory.decide(pid,[True])
    assert memory.export_markdown(key)["markdown"].startswith(b["text"])
    assert memory.export_markdown(key,1)["markdown"]==first

def test_grant_reused_only_within_pass(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from apps.workbench.backend.application import reader_evidence as access
    from apps.workbench.backend import private_funding as funding
    from sec_agent.research_foundation import project_work_sources as sources

    service = SimpleNamespace(attachment_store=object(),sdk=object())
    checked,policies=[],[]
    deps=[dict(asset_kind="desk_reference",owner="me",source_thread=s) for s in ("a","b","c")]
    monkeypatch.setattr(access,"_origins",lambda *args:([],set(),deps))
    monkeypatch.setattr(funding.policy,"settings_from",lambda env:None)
    def policy(meta,tid,*args):
        policies.append(tid)
        return dict(owner_id="me",organization_id="org",project_id="other" if tid=="c" else "p")
    async def header(*args):
        return dict(metadata={"sponsorship":True})
    async def grant(row):
        checked.append(row["project_id"])
        if len(checked)>2:
            raise PermissionError()
    monkeypatch.setattr(sources,"header",header)
    monkeypatch.setattr(funding.policy,"for_thread",policy)
    monkeypatch.setattr(funding,"permitted",grant)
    thread=dict(thread_id="t",metadata=dict(owner_id="me",sponsorship=True))
    assert asyncio.run(access.authorize(service,thread))==deps
    assert checked==["p","other"] and policies==["t","a","b","c"]
    with pytest.raises(HTTPException):
        asyncio.run(access.authorize(service,thread))
    assert checked==["p","other","p"]


def test_only_current_turn_native_receipt_binds_to_answer():
    import json
    pid="a"*32
    rows=[dict(type="human",content="研究",id="h"),
          dict(type="ai",content="",tool_calls=[dict(id="ok",name="WriteWorkingNote")]),
          dict(type="tool",tool_call_id="ok",content=json.dumps(dict(proposed=True,proposal_id=pid))),
          dict(type="ai",content="原答",id="a"),dict(type="human",content="继续",id="h2"),
          dict(type="tool",tool_call_id="ok",content=json.dumps(dict(proposed=True,proposal_id=pid))),
          dict(type="ai",id="b",content="说自己已提交")]
    (a,b),pending=review_answers(dict(values=dict(messages=rows)))
    assert a["proposal_receipts"]==[pid]
    assert not pending and not b.get("proposal_receipts")


def test_writes_keep_their_frozen_version_and_exclude_unchanged():
    import json
    rows=[dict(type="human",content="研究",id="h")]
    for i,status in enumerate([dict(saved=True),dict(saved=True,unchanged=True),dict(saved=False)]):
        rows.extend([dict(type="ai",content="",tool_calls=[dict(id=str(i),name="WriteWorkingNote")]),
                     dict(type="tool",tool_call_id=str(i),content=json.dumps(dict(note_id="a"*32,version=i+1,**status)))])
    rows.append(dict(type="ai",id="a",content="完成"))
    answers,_=review_answers(dict(values=dict(messages=rows)))
    assert answers[0]["paper_receipts"]==[dict(id="a"*32,version=1)]
