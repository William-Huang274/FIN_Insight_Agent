"""Join audited old navigation to the reviewed active registry. No publication or authority."""
from collections import Counter
from pathlib import Path
import argparse
import json

from .audit_library_release import checked_path


def rows(path):
    with path.open(encoding="utf-8-sig") as src:
        for line in src:
            yield json.loads(line)


def unique_by(values, key):
    result = {}
    for value in values:
        k = key(value)
        if k in result:
            raise ValueError("ambiguous_registry_identity")
        result[k] = value
    return result


def reconcile(old, current, pointer, output):
    active = unique_by(rows(checked_path(pointer["bindings"])),
                       lambda v: (v["source_id"],v["source_digest"],v["url"]))
    exclusions = {tuple(r["original_source_pair"][k] for k in ("source_id","source_digest"))
                  for r in rows(checked_path(pointer["exclusions"]))}
    generation = unique_by(rows(current),lambda v:v["key"])
    if set(generation)!={v["document_id"] for v in active.values()} or len(active)!=pointer["active_bindings"]:
        raise ValueError("incomplete_audit")
    seen=set()
    counts=Counter()
    lanes=Counter()
    for prior in rows(old):
        key=(*prior["source"],prior["url"])
        if key in seen:
            raise ValueError("duplicate_prior_identity")
        seen.add(key)
        reasons=[]
        metrics=prior["metrics"]
        if metrics.get("exact_parent_span",0)!=metrics["nodes"] or metrics.get("mixed_source"):
            reasons.append("verify_prior_source")
        if key[:2] in exclusions:
            if key in active:
                raise ValueError("excluded_source_present_in_active_registry")
            reasons.append("excluded")
        current_key=None
        lane=None
        if key in active:
            doc=active[key]
            current_key=doc["document_id"]
            lane=generation[current_key]["lane"]
            stats=generation[current_key]["counters"]
            if doc.get("historical_same_version_proven") is not True:
                reasons.append("same_version_unconfirmed")
            if stats.get("artifact_error"):
                reasons.append("recover_artifact")
            for failure in ("bad_block","bad_bounds","piece_digest_mismatch","missing_page","bad_page",
                            "page_gap","reported_changed","no_pieces","page_warning"):
                if stats.get(failure):
                    reasons.append(failure)
            if lane in ("structured","derived"):
                reasons.append("structured_or_restricted")
            if not stats.get("authorized"):
                reasons.append("no_embedding_grant")
            if not reasons or reasons==["no_embedding_grant"]:
                reasons.append("compare_new_projection")
            lanes[lane]+=1
        elif "excluded" not in reasons:
            reasons.append("unmapped")
        counts.update(reasons)
        print(json.dumps(dict(old=prior["id"],current=current_key,lane=lane,
              prior_nodes=metrics["nodes"],holds=reasons)),file=output)
    if set(active)-seen:
        raise ValueError("active_source_missing_from_prior_release")
    return dict(prior=len(seen),active=len(active),lanes=lanes,holds=counts)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("prior","current","pointer","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    with args.output.open("x",encoding="utf8") as out:
        print(json.dumps(reconcile(args.prior,args.current,
                                   json.loads(args.pointer.read_bytes()),out)))


if __name__=="__main__":
    main()
