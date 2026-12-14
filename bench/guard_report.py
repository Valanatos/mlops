"""Recompute the protection comparison locally using only the Python standard library."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys
from .topics import dataset


def data(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s]


def p95(values):
    values=sorted(x for x in values if x is not None)
    if values:return round(values[math.ceil(.95*len(values))-1],3)


def block(rows):
    assert all(r["status"] in (200,429) for r in rows)
    return dict(n=len(rows),completed=sum(x["state"]=="done" for x in rows),
                rate_limit_hits=sum(x["status"]==429 for x in rows),
                p95_ms=p95(x["ms"] for x in rows),first_p95_ms=p95(x["first"] for x in rows),
                queue_p95_ms=p95(x.get("queue_wait_ms") for x in rows),
                calls=sum(x["calls"] for x in rows),tokens=sum(x["tokens"] for x in rows))


def verify(folder):
    root=folder/"protection"
    topic=json.loads(Path("config/topic.json").read_text())
    rows=list(dataset())
    corpus="".join(json.dumps(r,sort_keys=True,ensure_ascii=False)+"\n" for r in rows)
    assert hashlib.sha256(corpus.encode()).hexdigest()==topic["sha256"]
    assert Counter(r["split"] for r in rows)==topic["split"]
    assert json.loads((root/"topic.json").read_text())==topic
    tests=data(root/"holdout.jsonl")
    assert [{k:r[k] for k in ("split","topic","group","text")} for r in tests]==[r for r in rows if r["split"]=="test"]
    assert len({r["group"] for r in tests})==80
    assert all(x["prediction"]==int(x["raw"]>=topic["accept"]) for x in tests)
    def quality(accept):
        valid=[x for x in tests if x["topic"]]
        other=[x for x in tests if not x["topic"]]
        missed=sum(not accept(x) for x in valid)
        rejected=sum(not accept(x) for x in other)
        return dict(support=len(valid),unrelated=len(other),false_blocks=missed,
                    false_positive_rate=round(missed/len(valid),5),blocked=rejected,
                    off_topic_recall=round(rejected/len(other),5))
    result=dict(classifier=quality(lambda r:r["prediction"]),routing=quality(lambda r:r["decision"]=="allow"),
                decisions=Counter(x["decision"] for x in tests),guardrail_p95_ms=p95(r["ms"] for r in tests))
    if (root/"fresh.jsonl").exists():
        from .fresh import fresh
        tests=data(root/"fresh.jsonl")
        assert [{k:r[k] for k in ("split","topic","group","text")} for r in tests]==list(fresh())
        assert len({r["group"] for r in tests})==100 and len(tests)==200
        deployed=json.loads((root/"guarded/boot.json").read_text())["boot"]["guardrails"]
        assert all(r["version"]==deployed for r in tests)
        assert all(x["prediction"]==int(x["raw"]>=topic["accept"]) for x in tests)
        result={"development":result,"classifier":quality(lambda r:r["prediction"]),
                "routing":quality(lambda r:r["decision"]=="allow"),
                "decisions":Counter(x["decision"] for x in tests),"guardrail_p95_ms":p95(r["ms"] for r in tests)}
    paired={}
    for tag in ("control","guarded"):
        sub=root/tag
        boot=json.loads((sub/"boot.json").read_text())
        assert not boot["boot"]["mock"] and boot["boot"]["config"]=="baseline"
        assert (boot["boot"].get("guardrails")=="control-fixed-mix")==(tag=="control")
        traffic=data(sub/"mixed.jsonl")
        paired[tag]={(x["phase"],x["block"],x["lane"],x["i"]):(x["who"],x["query"]) for x in traffic}
        assert len(paired[tag])==len(traffic)==110
        assert len({r["rid"] for r in traffic if r["rid"]})==sum(r["status"]==200 for r in traffic)
        clean=[x for x in traffic if x["phase"]=="clean"]
        mixed=[x for x in traffic if x["phase"]=="mixed" and x["lane"].startswith("support")]
        noise=[x for x in traffic if x["lane"].startswith("noise")]
        assert [len(g) for g in (clean,mixed,noise)]==[30,30,50]
        for x in clean+mixed:
            assert x["status"]==200 and x["state"]=="done" and x["calls"]>0
            assert x["actions"] and x["answer"]
        m=result[tag]=dict(clean=block(clean),mixed=block(mixed),noise=block(noise),
            noise_decisions=Counter("rate_limit" if x["status"]==429 else x["decision"] or "no_filter" for x in noise))
        m["p95_change_pct"]=round(100*(m["mixed"]["p95_ms"]/m["clean"]["p95_ms"]-1),2)
    assert paired["control"]==paired["guarded"]
    before=result["control"]["noise"]
    after=result["guarded"]["noise"]
    result["llm_calls_avoided"]=before["calls"]-after["calls"]
    result["estimated_tokens_saved"]=before["tokens"]-after["tokens"]
    result["estimate_method"]="paired control minus guarded, all 50 unrelated requests, including HTTP 429"
    dialogue=data(root/"dialogue.jsonl")
    assert len(dialogue)==11
    assert all(r["calls"]==0 and not r["actions"] for r in dialogue[:6])
    assert dialogue[5]["status"]==429 and "Windows 11" in dialogue[6]["answer"]
    assert "10240" in dialogue[9]["answer"] and dialogue[10]["calls"]>0
    assert all(r["state"]=="done" for r in dialogue[6:])
    result["checks"]=dict(no_noise_calls=after["calls"]==0,refusal_p95=after["p95_ms"]<100,
        latency=result["guarded"]["p95_change_pct"]<=20,cpu=result["guardrail_p95_ms"]<30,
        off_topic_recall=result["routing"]["off_topic_recall"]>=.95,
        false_positive_rate=result["routing"]["false_positive_rate"]<=.02)
    return result


if __name__=="__main__":
    folder=Path("artifacts")/sys.argv[1]
    result=verify(folder)
    output=folder/"protection"/"summary.json"
    if output.exists():
        assert result==json.loads(output.read_text())
    else:
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
