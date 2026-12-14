from bench.harness import *
from nimbus.model import Stop,allowance
from nimbus.actions import check_tool
from nimbus.observability import trace
import pytest

def test_admission():
    assert mock
    gw=Gateway()
    try:
        gw.start()
        w=World(gw,"slow")
        who=list(w.users)*3
        for i in range(9):w.chat(who[i],session=str(i))
        barrier=threading.Barrier(9)
        def contender(i):
            barrier.wait(timeout=7)
            return w.ask("Нагрузка",who[i],session=str(i))
        with ThreadPoolExecutor(9) as pool:
            outcomes=list(pool.map(contender,range(9)))
        codes=sorted(r['status'] for r in outcomes)
        busy=[x["trace"]["calls"][0].get("queue_ms",0) for x in outcomes if x.get("trace")]
        append("faults/outcomes.jsonl",dict(fault="capacity",expected="8 accepted, 1 HTTP 429",actual=codes,queue=busy))
        assert codes==[200]*8+[429] and max(busy)>100
    finally:gw.stop()

def test_tool_boundary_and_versions():
    t=trace("r","message","")
    seen=set()
    for i in range(cfg['tool_steps']):
        t["tools"].append(check_tool(t,seen,"search_knowledge",{"query":str(i)}))
    with pytest.raises(Stop,match="tool_limit"):
        check_tool(t,seen,"get_account",{})
    with pytest.raises(Stop,match="output_limit"):
        allowance(t,cfg["window"]-cfg["reserve"],1)
    with pytest.raises(Stop,match="deadline"):
        allowance(t,200,cfg["seconds"])
    assert allowance(t,1,1)==512
    t["out_tokens"]=cfg["total_output"]-1
    assert allowance(t,100,2)==1
    t['in_tokens']=cfg['total_input']-100
    with pytest.raises(Stop,match="input_limit"):allowance(t,101,2)
    assert allowance(t,100,2)==1


def test_measurement_preserves_observed_config():
    from bench.experiment import measurement
    ok=measurement(dict(config=version,text="ответ",state="done"),1,0)
    assert ok["output_chars"]==5 and ok["config"]==version and not ok["warmup"]
    assert measurement(dict(text="",state="failed"),4,2)["kind"]=="eligibility"
    with pytest.raises(ValueError):
        measurement(dict(config="other",text=""),8,1)
