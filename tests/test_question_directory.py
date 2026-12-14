"""Pure navigation and ranking boundaries. No provider, project or session writes."""
from types import SimpleNamespace

import pytest

from apps.workbench.backend.application.question_directory import Directory, detail_fields
from sec_agent.research_foundation import research_questions as q
from sec_agent.research_foundation.history_discovery import diversify


def test_scope_date_and_unknown_never_infer_from_title():
    def key(owner="a", project="p", day="2026-05-01", text="Compare A and B", draft="1"):
        return q.organization(owner,project,"r",draft,text,day).automatic
    assert key() == key(draft="2",text=" Compare A and B ",day="2026-05-02T03:00:00+08:00")
    assert len({key(),key(owner="b"),key(project="other"),key(day="2026-05-02"),
                key(text="different"),key(day=None),key(day=None,draft="2")}) == 7
    assert key(text=None) != key(text=None,draft="2")
    a = q.personal("a",{},"t",{},"q","2026-05-01")
    b = q.personal("a",{},"t",{"sponsorship":{"project_id":"p"}},"q","2026-05-01")
    assert a.scope != b.scope


def test_separate_a_second_time_and_no_cross_reader_transfer(tmp_path):
    def item(n):
        return q.organization("owner","p",n,n,"same","2026-06-01")
    a,b = item("a"),item("b")
    split=q.assign(tmp_path,"owner",a,"separate")
    assert q.assign(tmp_path,"owner",a,"separate")==split
    linked=q.assign(tmp_path,"owner",b,"link",a)
    assert linked["question_group_id"]==split["question_group_id"]
    assert linked["question_edition_id"]!=split["question_edition_id"]
    q.assign(tmp_path,"owner",b,"pin")
    assert not q.choices(tmp_path,"other").fields(b)["is_reference"]
    detached=q.assign(tmp_path,"owner",a,"separate")
    assert detached["question_group_id"]!=linked["question_group_id"]
    assert q.choices(tmp_path,"owner").fields(b)["is_reference"]
    with pytest.raises(ValueError):
        q.assign(tmp_path,"owner",a,"link",q.organization("owner","elsewhere","c","3","same","2026-06-01"))
    q.assign(tmp_path,"owner",b,"reset")
    assert not q.choices(tmp_path,"owner").fields(b)["is_reference"]


def test_direct_link_matches_closed_directory_row_and_submission():
    d=Directory(SimpleNamespace(),"owner")
    thread=dict(thread_id="e",metadata={"research_as_of":"2026-06-01"},status="interrupted")
    grant=dict(project_id="p",draft_id="d",question="q",execution_closed=True,run_id="r")
    view=detail_fields(d,thread,{"values":{}},grant=grant)
    assert view["execution_closed"] and view["record_state"]=="closed"
    assert view["question_group_id"]==q.organization("owner","p","e","d","q","2026-06-01").automatic
    state={"values":{"task_outcome":{"artifact_status":"submitted","artifact_kind":"report"},
                     "report":{"narrative_markdown":"ready"}}}
    assert detail_fields(d,thread,state,grant=grant)["record_state"]=="submitted_report"


def test_diversity_keeps_strong_reports_and_does_not_promote_issuer_only():
    def hit(group,score,*,report=False,metric=True,edition="one",pin=False):
        return dict(question_group_id=group,question_edition_id=edition,score=score,
                    matched_requested_metric=metric,is_reference=pin,
                    kind="native_report" if report else "native_dialogue",
                    artifact_kind="report" if report else "answer",artifact_status="submitted")
    answer,report,other,repeat,weak=hit("a",50),hit("a",48,report=True),hit("b",45),hit("a",44),hit("c",12,metric=False)
    later=hit("a",39,report=True,edition="two",pin=True)
    def order():
        return diversify([answer,report,other,repeat,later,weak],lambda h:h,score=lambda h:h["score"])
    assert order()==[report,other,later,answer,repeat,weak]
    report["artifact_status"]="draft"
    assert order()==[answer,other,later,report,repeat,weak]
    report["artifact_status"]="submitted"
    report["score"]=47
    assert order()[0] is answer
    answer["is_reference"]=True
    report["score"]=49
    assert order()[0] is answer
