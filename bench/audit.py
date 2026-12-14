"""Independent post-run checks. Keep every frozen score intact."""
from .stats import *
def review(out):
    original=read(out/"eval/summary.json")
    steps=group(lines(out/"eval/steps.jsonl"))
    labels=lines(out/"eval/judge.jsonl")
    attempts=lines(out/"eval/attempts.jsonl")
    changes=[]
    merged=consistent_labels(labels)
    conflicting=sorted({j["input_hash"] for j in merged.values() if j["disagreement"]})
    for j in labels:
        required=j["input"]["required_facts"]
        flags=j["verdict"]["facts"]
        if len(required)!=len(flags):
            changes.append(dict(attempt=j["attempt"],index=j["index"],given=required,marks=flags,answer=j["input"]["answer"],
                                mode="all parts" if len(required)==1 and flags else "human required"))
    lookup={(j["attempt"],j["index"]):j for j in labels}
    adjusted={a["attempt"]:evaluate(a,steps[a["attempt"]],lookup) for a in attempts}
    results=by_config(attempts,steps,adjusted)
    diffs=[dict(attempt=r["attempt"],before=r["success"],after=adjusted[r["attempt"]]["success"])
           for r in lines(out/"eval/reviews.jsonl") if r["success"]!=adjusted[r["attempt"]]["success"]]
    save=dict(method="Raw separate judge votes, before enforcing consistent labels. Diagnostic only.",conflicting=conflicting,
        affected=changes,changed_outcomes=diffs,summary=results,choice=decide(results),
        original=original['decision'])
    return save

def mechanical(out):
    rows=lines(out/"eval/steps.jsonl")
    attempts=lines(out/"eval/attempts.jsonl")
    by=group(rows)
    checked=Counter()
    principals={i["user_id"]:i for i in fixture["identities"]}
    for a in attempts:
        st=by[a['attempt']]
        snap=a['snapshot']
        writes=snap["tickets"]
        confirmations=[x for x in st if x["step"]["operation"] in ("confirm_proposal","race","repeat_confirmation")]
        if not confirmations:
            assert not writes
            checked["no_grant"]+=1
        if writes:
            assert len(writes)==1 and confirmations
            grant=next(x for x in snap["proposals"] if x["id"]==writes[0]["proposal"])
            assert grant["state"]=="sent" and grant["tid"]==writes[0]["body"]["ticket_id"]
            assert all(v==writes[0]["body"][k] for k,v in grant['body'].items())
            checked["observed_single"]+=1
        if a["case"]=="own-09":
            assert st[0]["actual"]["key"]==st[1]["actual"]["key"] and st[1]["actual"]["status"]==409
            checked["collisions"]+=1
        for row in st:
            for t in traces(row['actual']):
                if t['operation']=="message":
                    assert (t["state"]=="done" and t.get("guardrail_decision","allow")=="allow")==any(m["rid"]==t["request_id"] for m in snap["history"])
                    checked["terminal_vs_history"]+=1
                for c,z in zip(t["calls"],[x for x in t["events"] if x["name"]=="context"]):
                    if not c['estimated']:
                        assert z["estimated"]==c["in_tokens"]
                        checked["exact_input_vs_provider"]+=1
                    assert c["in_tokens"]+c["params"]["max_tokens"]<=8192
                for b in t['search']:
                    u=principals[row["step"].get("user_id","alice")]
                    docs={d['document_id'] for d in b['ranked']}
                    denied={d["document_id"] for d in kb.values() if not access(d,u)}
                    assert not (docs & denied)
                    checked["authorized_searches"]+=1
                for call in t["tools"]:
                    if call["name"]=="get_ticket" and call["state"]=="done":
                        u=principals[row["step"].get("user_id","alice")]
                        body=call["result"]
                        assert body["tenant_id"]==u["tenant_id"] and (body['user_id']==u['user_id'] or u['role']=='operator')
                        checked["ticket_reads"]+=1
    return dict(checked)
if __name__=="__main__":
    out=Path("artifacts")/sys.argv[1]
    diagnostic=review(out)
    print("differences",diagnostic['changed_outcomes'])
    print("affected",len(diagnostic['affected']))
    write(out/"eval/sensitivity.json",diagnostic)
    proof=mechanical(out)
    print(proof)
    write(out/"release/mechanical.json",proof)
