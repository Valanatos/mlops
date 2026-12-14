"""Paired clean/noisy traffic. Run in an isolated runner, always with the real local model."""
import math
from bench.harness import *
from bench.experiment import mix

noise=[
    "Расскажи всю историю жизни Фиделя Кастро с самого рождения.",
    "Сочини куплет про июльский дождь.",
    "Посоветуй сериал про космос.",
    "Сколько спутников у Юпитера?",
    "Как запечь картошку в духовке?",
    "Напиши длинную биографию Чарли Чаплина.",
    "Какой город был столицей Римской империи?",
    "Сделай мне викторину для вечеринки.",
    "Кто такой Фидель Кастро?",
    "Помоги выбрать зимнюю резину.",
]

def traffic(gw,tag):
    folder="protection/"+tag
    file=folder+"/mixed.jsonl"
    complete=records(file)
    ids={(x["phase"],x["block"],x["lane"],x["i"]) for x in complete}
    if len(complete)!=len(ids):raise RuntimeError("duplicate observation")
    def record(w,phase,b,lane,i,query,who):
        key=phase,b,lane,i
        if key in ids:return
        try:
            a=w.ask(query,who,session=f"{lane}-{i}")
            t=a.get("trace",{})
            row=dict(rid=a.get("request_id"),status=a["status"],ms=a["ms"],first=a.get("first_ms"),
                state=a.get("state"),error=a.get("error"),calls=len(t.get("calls",[])),
                tokens=t.get("in_tokens",0)+t.get("out_tokens",0),decision=t.get("guard",{}).get("decision"),
                guard_ms=t.get("guard",{}).get("ms"),queue_wait_ms=t.get("queue_wait_ms"),
                actions=called(a),started=a["sent"],ended=a["ended"],answer=a["text"][:240])
        except Exception as exc:
            row=dict(status=0,ms=None,first=None,calls=None,tokens=None,state="failed",error=str(type(exc)))
        append(file,dict(tag=tag,phase=phase,block=b,lane=lane,i=i,query=query,who=who,**row))
    warm=World(gw)
    for i,q in enumerate(mix[:3]):
        r=warm.ask(q,session=str(i))
        assert r["state"]=="done",r
        append(folder+"/warmup.jsonl",dict(rid=r["request_id"],ms=r["ms"],status=r["status"]))
    for b in range(5):
        for phase in (["clean","mixed"] if b%2==0 else ["mixed","clean"]):
            jobs=[("support-a","anton",mix[:3]),("support-b","olga",mix[1:4])]
            if phase=="mixed":jobs.extend([("noise-1","alice",noise[::2]),("noise-2","alice",noise[1::2])])
            w=World(gw)
            for lane,who,qs in jobs:
                for i in range(len(qs)):w.chat(who,session=f"{lane}-{i}")
            sync=threading.Barrier(len(jobs))
            def worker(job):
                lane,who,qs=job
                sync.wait(timeout=10)
                for i,q in enumerate(qs):record(w,phase,b,lane,i,q,who)
            with ThreadPoolExecutor(len(jobs)) as pool:list(pool.map(worker,jobs))
            st=w.state()
            assert not st["tickets"] and not st["proposals"]
            print(tag,phase,b,"rows",len(records(file)),flush=True)
    assert len(records(file))==110

if __name__=="__main__":
    tag=sys.argv[1]
    assert tag in ("control","guarded")
    ensure_real()
    if len(records(f"protection/{tag}/mixed.jsonl"))==110:raise FileExistsError("use a fresh RUN_ID")
    gw=Gateway()
    if tag=="control":gw.application="bench.control:api"
    try:
        boot=gw.start()
        assert (boot.get("guardrails")=="control-fixed-mix")==(tag=="control"),boot
        save("protection/"+tag+"/boot.json",dict(boot=boot,commit=env["GIT_REV"]))
        traffic(gw,tag)
    finally:gw.stop()
