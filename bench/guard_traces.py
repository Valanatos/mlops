"""Join test requests to the running local Phoenix without exporting request text."""
import json
import os
import sys
import urllib.request
from pathlib import Path
from .guard_report import data


def collect(directory):
    port=int(os.environ.get("TRACE_PORT","6006"))
    traces=[]
    for row in data(directory/"dialogue.jsonl"):
        if row["status"]==429:
            assert not row["request_id"] and not row["trace_id"]
            continue
        tid=row["trace_id"]
        url=f"http://127.0.0.1:{port}/v1/projects/NimbusDesk/spans?limit=100&trace_id={tid}"
        with urllib.request.urlopen(url,timeout=10) as res:
            spans=json.load(res)["data"]
        assert spans and all(s["attributes"]["request_id"]==row["request_id"] and
                             s["context"]["trace_id"]==tid for s in spans)
        assert "dummy-51893" not in json.dumps(spans,ensure_ascii=False)
        root,=[s["attributes"] for s in spans if s["name"].startswith("message ")]
        decision=root["nimbus.guardrail_decision"]
        names=[s["name"] for s in spans]
        assert decision==row["decision"]["decision"] and names.count("guardrail")==1
        assert names.count("chat.completions")==row["calls"]
        if decision!="allow":
            assert not set(names).intersection({"history","memory","context","chat.completions","search"})
        traces.append(dict(request_id=row["request_id"],trace_id=tid,decision=decision,
            latency_ms=float(root["nimbus.guardrail_latency_ms"]),queue_ms=float(root["nimbus.queue_wait_ms"]),
            avoided=int(root["nimbus.llm_calls_avoided"]),spans=sorted(names)))
    return traces


if __name__=="__main__":
    directory=Path("artifacts")/sys.argv[1]/"protection"
    result=collect(directory)
    dest=directory/"phoenix.json"
    if dest.exists():
        assert json.loads(dest.read_text(encoding="utf-8"))==result
    else:
        dest.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Phoenix trace IDs matched:",len(result),"static responses:",sum(t["avoided"] for t in result))
