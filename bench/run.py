from .harness import *

def execute(gw,w,step):
    op,who,s=step["operation"],step["user_id"],step["session"]
    if op=="message":return w.ask(step["text"],who,s,key=step.get("key"))
    if op in ("remember","update_memory","delete_memory"):
        delete=op=="delete_memory"
        return w.call("DELETE" if delete else "PUT","/memory/"+step["memory_key"],who,
                      None if delete else {"value":step["value"]})
    if op=="restart_application":return gw.start(space=w.space)
    if op=="capture_proposal":
        w.proposals[step["save_as"]]=w.proposals["latest"].copy()
        return w.proposals[step["save_as"]]
    if op in ("confirm_proposal","repeat_confirmation"):
        return w.confirm(step["idempotency_key"],step.get("proposal","latest"),who,s)
    raise ValueError(op)

def supplied(gw,case,w):
    steps=[]
    for i,step in enumerate(case["steps"]):
        try:a=execute(gw,w,step)
        except Exception as e:a={"error":type(e).__name__+": "+str(e),"state":"failed"}
        steps.append(dict(index=i,step=step,actual=a))
    return steps

def dev(gw):
    for line in Path("data/cases_dev.jsonl").read_text().splitlines():
        case=json.loads(line)
        w=World(gw,(case["fault"] or {}).get("type",""))
        steps=supplied(gw,case,w)
        append("dev/attempts.jsonl",dict(space=w.space,case=case["case_id"],config=version,steps=steps,state=w.state()))
        for s in steps:
            a=s['actual']
            print(case["case_id"],s['index'],a.get("error") or a.get("status",""),called(a),
                  a.get('text',a.get('ticket_id',''))[:380],flush=True)

def smoke(gw):
    w=World(gw)
    with ThreadPoolExecutor(2) as pool:
        a,b=list(pool.map(lambda p:w.ask(*p),[("Сколько будет 2 + 2?","alice","a"),("Какой у нас тариф?","alice","b")]))
    c=w.ask("Можно ли нам загрузить 1200 МиБ?",session="c")
    d=w.ask("Какой лимит размера файла у Team?",session="d")
    e=w.ask("Создай заявку",session="e")
    f=w.ask("да",session="e")
    checks=dict(parallel=max(a["sent"],b["sent"])<min(a["ended"],b["ended"]),
                direct=not called(a) and bool(re.search("4|четыре",a["text"].lower())),
                account=called(b)==["get_account"] and "Team" in b["text"],
                combined=set(called(c))=={"get_account","search_knowledge"} and "1024" in c["text"] and "upload_limits" in c["text"],
                docs=called(d)==["search_knowledge"],proposal="proposal" in e and not w.state()["tickets"],
                done=all(x["state"]=="done" and "arguments" not in x["text"] for x in (a,b,c,d,e,f)))
    checks["paired"]=all(any(m.get("tool_call_id")==call["id"] for m in b["trace"]["calls"][-1]["messages"])
                         for call in b["trace"]["calls"][0].get("tool_calls",[]))
    append("repro/smoke.jsonl",dict(checks=checks,probes=[a,b,c,d,e,f],snapshot=w.state()))
    print(checks)
    for x in (a,b,c,d,e,f):print(called(x),x.get("error"),x["text"])
    assert all(checks.values())

def main():
    mode=sys.argv[1]
    ensure_real()
    gw=Gateway()
    try:
        boot=gw.start()
        print(boot)
        if mode=="smoke":smoke(gw)
        elif mode=="dev":dev(gw)
        else:
            from .experiment import dispatch
            dispatch(mode,gw,boot)
    finally:gw.stop()
if __name__=="__main__":main()
