"""Admin job for approved public report windows. No user input is an authorization.

The worker accepts an already authorized Archive. Dispatch is optional, capped,
and isolated by provider signature. Failed and unknown provider records are kept.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from types import SimpleNamespace


from retrieval.source_hybrid import CachedRetrieval, Cache, source_chunks
from sec_agent.research_foundation import project_text_index as pt


def fingerprint(obj):
    return sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()


def save(path, body):
    with NamedTemporaryFile("w",dir=path.parent,delete=False,encoding="utf8") as f:
        json.dump(body,f)
    Path(f.name).replace(path)


def policy_at(folder):
    policy=json.loads((folder/"approved.json").read_text(encoding="utf8"))
    if not (policy.get("allow_body") is True and policy.get("allow_query") is True and policy.get("windows")):
        raise ValueError("public_project_permission_required")
    return policy


def metadata(book, policy):
    rows={k:book.detail(k) for k in policy["windows"]}
    if not all(r["allowed"] and r["grade"]=="disclosure" for r in rows.values()):
        raise ValueError("project_permission_changed")
    cards=pt.report_cards(rows,{},policy["hashes"])
    if {c["node_id"] for c in cards}!=set(rows):
        raise ValueError("unapproved_project_document")
    return cards


def config_for(book, policy, profile, suite):
    measurement=profile.get("measurement") or {}
    if (measurement.get("dimensions")!=1024 or not measurement.get("fingerprint") or
        profile.get("model") not in ("text-embedding-v4","qwen3.7-text-embedding") or
        profile.get("url","").rstrip("/")!="https://dashscope.aliyuncs.com/compatible-mode/v1"):
        raise ValueError("unsupported_or_unmeasured_embedding_space")
    if not suite or not any(q.get("keys") for q in suite):
        raise ValueError("frozen_positive_controls_required")
    for q in suite:
        if not q["query"].strip() or not q["keys"] or not set(q["keys"])<=policy["windows"].keys():
            raise ValueError("invalid_approved_control")
    return dict(scope=book.s,policy=fingerprint(policy),model=profile["model"],
                space=fingerprint([profile["model"],profile["url"],measurement.get("version"),
                                   measurement.get("reported_model"),measurement["fingerprint"]]),
                dimensions=1024,pipeline="report-body-v1",suite=fingerprint(suite))


def current(db):
    row=db.execute("SELECT current FROM routing WHERE id=1").fetchone()
    return row[0] if row else "legacy"


def routes(root):
    db=sqlite3.connect(root/"releases.sqlite",timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS routing(id INTEGER PRIMARY KEY,current TEXT,previous TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS changes(old TEXT,new TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP)")
    return db


class ProjectJob:
    def __init__(self, book, profile, suite):
        self.book=book
        self.root=book.path.parent/"report-search"/book.s
        self.policy=policy_at(self.root)
        self.suite=suite
        self.config=config_for(book,self.policy,profile,suite)
        self.version=fingerprint(self.config)
        self.folder=self.root/"releases"/self.version
        self.folder.mkdir(parents=True,exist_ok=True)
        self.cards=metadata(book,self.policy)
        self.windows=self.policy["windows"]
        self.sections=pt.report_sections(book,self.cards,self.windows)
        if set(self.windows)!={s["archive_key"] for s in self.sections}:
            raise ValueError("project_text_changed")
        self.identity=SimpleNamespace(embedding_model=self.config["model"],rerank_model="qwen3-rerank")
        self.texts=list(dict.fromkeys(c["text"] for c in source_chunks(self.sections)))
        self.scope="report-body-v1:"+book.s
        self.vector_path=self.folder/"vectors"

    def check(self):
        if (policy_at(self.root)!=self.policy or metadata(self.book,self.policy)!=self.cards or
            fingerprint(self.suite)!=self.config["suite"]):
            raise ValueError("scope_or_controls_changed")

    def build(self, *, api=None, max_requests=0, reuse=None):
        """Run as a background worker. A stop file or a zero ceiling pauses before new calls."""
        self.check()
        if (self.folder/"sealed.json").exists():
            return self.verify()
        if api and (api.embedding_model!=self.identity.embedding_model or api.rerank_model!=self.identity.rerank_model):
            raise ValueError("model_mismatch")
        if type(max_requests) is not int or max_requests<0:
            raise ValueError("invalid_request_limit")
        if reuse:
            from sec_agent.agent_runtime.embedding_health import compare
            if compare(reuse["previous"],reuse["new"])["state"]!="consistent":
                raise ValueError("embedding_space_changed")
            if config_for(self.book,self.policy,reuse["new"],self.suite)!=self.config:
                raise ValueError("profile_changed")
            old,model=pt.active_report_index(self.root,self.policy)
            if (model!=self.config["model"] or old==self.root or
                json.loads((old/"sealed.json").read_text())["config"]["space"]!=self.config["space"]):
                raise ValueError("unverified_baseline_space")
        with Cache(self.vector_path) as store:
            client=CachedRetrieval(store,api or self.identity,self.scope,prepare=True)
            if reuse:
                with Cache(old/"vectors") as prev:
                    for text in self.texts:
                        k=client.key("vector",text)
                        if (v:=prev.get(k)) is not None:
                            store.add(k,v)
            def progress(state):
                data=dict(version=self.version,state=state,total=len(self.texts),
                          ready=sum(store.get(client.key("vector",t)) is not None for t in self.texts),
                          requests=client.calls)
                save(self.folder/"progress.json",data)
                return data
            # Fixed partitions keep blocked requests stable across a worker restart.
            progress("checking")
            for i in range(0,len(self.texts),10):
                batch=self.texts[i:i+10]
                if all(store.get(client.key("vector",t)) is not None for t in batch):
                    continue
                self.check()
                if api is None or client.calls>=max_requests or (self.folder/"STOP").exists():
                    return progress("paused")
                try:
                    client.embed_documents(batch)
                except Exception:
                    progress("check_provider_ledger")
                    raise
                progress("preparing")
            self.check()
            status=progress("prepared")
        receipt=pt.report_receipt(self.book,self.policy,self.sections,self.identity,directory=self.folder)
        self.ensure_vectors(receipt)
        save(self.folder/"sealed.json",dict(config=self.config,receipt=fingerprint(receipt)))
        return status

    def ensure_vectors(self,receipt):
        keys=[k for r in receipt["records"].values() for k in r["keys"]]
        if not keys or pt.cached_vectors(self.folder,keys)!=len(keys):
            raise ValueError("missing_or_invalid_vector")

    def verify(self):
        self.check()
        seal=json.loads((self.folder/"sealed.json").read_text())
        receipt=json.loads((self.folder/"body-readiness.json").read_text())
        if self.config!=seal["config"] or fingerprint(receipt)!=seal["receipt"]:
            raise ValueError("candidate_receipt_changed")
        self.ensure_vectors(receipt)
        return dict(version=self.version,state="prepared",ready=len(self.texts))

    def compare(self, baseline_api, candidate_api):
        self.verify()
        with closing(routes(self.root)) as db:
            version=current(db)
        old=pt.active_report_index(self.root,self.policy)
        results=[]
        for case in self.suite:
            ranks=[]
            for api,selected in [(baseline_api,old),(candidate_api,(self.folder,self.identity.embedding_model))]:
                self.check()
                hits=pt.rank_report_sections(self.book,case["query"],self.cards,self.windows,{},api=api,selected=selected)
                positions=[]
                for key in case["keys"]:
                    if key not in hits:
                        positions.append(None)
                        continue
                    place=hits[key]["read_location"]
                    _,pages=self.book.report_text(key)
                    body=pages[place["pdf_page"]-1] if "pdf_page" in place else "\n\n".join(pages)
                    expected=case["evidence"][key]
                    if not expected:
                        raise ValueError("missing_frozen_evidence")
                    snippet=body[place["offset"]:place["offset"]+3600]
                    positions.append(list(hits).index(key)+1 if all(t in snippet for t in expected) else None)
                ranks.append(max(positions) if all(positions) else None)
            before,after=ranks
            results.append(dict(case=fingerprint(case),baseline=before,candidate=after,
                passed=bool(after and after<=min(5,before or 5))))
        self.check()
        record=dict(version=self.version,baseline=version,results=results,passed=all(r["passed"] for r in results))
        save(self.folder/"comparison.json", record)
        return record

    def switch(self, *, rollback=False):
        """CAS at project scope. Old assets, citations and releases are never rewritten."""
        with closing(routes(self.root)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            old=current(db)
            self.check()
            if rollback:
                if old!=self.version:
                    raise ValueError("not_current_release")
                new=db.execute("SELECT previous FROM routing WHERE id=1").fetchone()[0]
                if new!="legacy":
                    previous=self.root/"releases"/new
                    record=json.loads((previous/"sealed.json").read_text())
                    receipt=json.loads((previous/"body-readiness.json").read_text())
                    previous_keys=[k for r in receipt["records"].values() for k in r["keys"]]
                    if (not previous_keys or fingerprint(receipt)!=record["receipt"]
                            or pt.cached_vectors(previous,previous_keys)!=len(previous_keys)):
                        raise ValueError("rollback_incomplete")
                    if (fingerprint(record["config"])!=new or record["config"]["policy"]!=self.config["policy"]
                            or record["config"]["scope"]!=self.book.s):
                        raise ValueError("rollback_scope_changed")
                else:
                    previous=self.root
                if not (previous/"vectors"/"records-v1.sqlite").is_file():
                    raise ValueError("rollback_cache_missing")
            else:
                self.verify()
                record=json.loads((self.folder/"comparison.json").read_text())
                if (record.get("passed") is not True or record.get("version")!=self.version
                        or record.get("baseline")!=old or old==self.version or
                        [r["case"] for r in record["results"]]!=[fingerprint(r) for r in self.suite]):
                    raise ValueError("comparison_not_current_or_failed")
                new=self.version
            db.execute("INSERT OR REPLACE INTO routing VALUES(1,?,?)",(new,old))
            db.execute("INSERT INTO changes(old,new) VALUES(?,?)",(old,new))
        return new



def main():
    """Run from the trusted local operator queue, never from a model tool call."""
    import argparse
    import os
    from contextlib import ExitStack
    from sec_agent.research_foundation.project_library import ProjectLibrary
    from sec_agent.research_foundation.research_archive import Archive
    from retrieval.qwen_api import QwenRetrieval
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=["plan","build","compare","switch","rollback"])
    parser.add_argument("--spec",type=Path,required=True)
    parser.add_argument("--version")
    parser.add_argument("--max-requests",type=int,default=0)
    args=parser.parse_args()
    spec=json.loads(args.spec.read_text(encoding="utf8"))
    root=Path(spec["library"])
    if not (root/"attachments.sqlite").is_file():
        raise ValueError("unknown_project_library")
    library=ProjectLibrary(root)
    library.scope(spec["owner"],spec["project"])
    book=Archive(library,spec["owner"],spec["project"])
    job=ProjectJob(book,spec["profile"],spec["controls"])
    if args.operation!="plan" and args.version!=job.version:
        raise ValueError("approval_does_not_match_frozen_candidate")
    cost=dict(purpose="approved public report index migration",input_characters=sum(map(len,job.texts)),
              output="one 1024-dimensional vector per distinct input and ranked source leads",
              quality_risk="cross-model vector incompatibility or wrong underlying report",
              reasoning="retrieval only",operation=args.operation,max_requests=args.max_requests,
              controls=len(job.suite),stop="permission or policy change, STOP file, unknown usage or cap")
    if args.operation=="plan":
        print(json.dumps(dict(version=job.version,inputs=len(job.texts),basis=cost)))
        return
    with ExitStack() as stack:
        def connect(model):
            api=QwenRetrieval(os.environ["QWEN_API_KEY"],embedding_model=model)
            stack.callback(api.close)
            return api
        if args.operation in ("build","compare"):
            save(job.folder/("basis-"+args.operation+".json"),cost)
        if args.operation=="build":
            result=job.build(api=connect(job.config["model"]) if args.max_requests>0 else None,
                             max_requests=args.max_requests,reuse=spec.get("reuse"))
        elif args.operation=="compare":
            if args.max_requests<4*len(job.suite):
                raise ValueError("comparison_budget_required")
            _,old=pt.active_report_index(job.root,job.policy)
            result=job.compare(connect(old),connect(job.config["model"]))
        else:
            result=dict(current=job.switch(rollback=args.operation=="rollback"))
    print(json.dumps(result))


if __name__=="__main__":
    main()
