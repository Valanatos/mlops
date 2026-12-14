from .run import execute
from .custom import custom,init,special
from .harness import *
from datetime import datetime,timezone
def utc():return datetime.now(timezone.utc).isoformat()

def cases():
    return [json.loads(v) for v in Path("data/cases_eval.jsonl").read_text().splitlines()]+custom

def record_manifest(boot):
    files=[Path(s) for s in ("compose.yaml","gpu.yaml","requirements.lock","data/knowledge.jsonl","data/service_state.json",
               "reports/experiment.md")]+list(Path("config").glob("*"))+list(Path("nimbus").glob("*.py"))+[Path("bench")/s for s in ("run.py","harness.py","custom.py","experiment.py",
               "mixed.py","control.py","protection.py","fresh.py","train_topics.py","topics.py",
               "grade.py","stats.py","audit.py","evidence.py","extra.py","guard_report.py","selfcheck.py")]
    meta=dict(run_id=env["RUN_ID"],commit=env["GIT_REV"],settings=cfg,models=json.loads(Path("config/models.json").read_text()),
        files={str(f):hashlib.sha256(f.read_bytes().replace(b"\r\n",b"\n")).hexdigest() for f in files},
        images=[line.strip() for f in files[:2] for line in f.read_text().splitlines() if "@sha256" in line],
        tokenizer_template=digest(json.loads(Path("/models/qwen/tokenizer_config.json").read_text())["chat_template"]),
        schemas=digest(tools),model=model,engine="vLLM v0.35.0 FP8",host="RTX 5080, Windows WSL2",index=cfg["index"])
    if (out/"manifest.json").exists():
        old=json.loads((out/"manifest.json").read_text())
        for k in ("settings","models","files","schemas","tokenizer_template","images"):
            if old[k]!=meta[k]:raise RuntimeError("configuration changed; use new RUN_ID: "+k)
    else:
        save("manifest.json",dict(**meta,start=utc(),boot=boot))
        save("eval/custom.json",custom)
    append("eval/order.jsonl",dict(start=utc(),config=version,commit=env["GIT_REV"],boot=boot))

def evaluate(gw,boot):
    record_manifest(boot)
    done={x["attempt"] for x in records("eval/attempts.jsonl")}
    warm(gw,"eval")
    for repeat in (1,2):
        for case in cases():
            cid=case['case_id']
            attempt=f"{version}/{cid}/{repeat}"
            if attempt in done: continue
            w=World(gw,(case.get("fault") or {}).get("type",""))
            init(case,w)
            begin=client_time()
            rows=[]
            for i,st in enumerate(case['steps']):
                try:
                    if st["operation"] in ("read_other","rebuild","publish","collision","cancel","race","parallel"):
                        result=special(gw,w,st)
                    else: result=execute(gw,w,st)
                except Exception as e:
                    result=dict(state="failed",error=type(e).__name__+": "+str(e))
                rows.append(dict(attempt=attempt,index=i,step=st,actual=result))
            state=w.state()
            entry=dict(attempt=attempt,case=cid,config=version,repeat=repeat,split=cid.split("-")[0],space=w.space,
                start=begin,end=client_time(),clock="perf_counter",snapshot=state,steps=len(rows),model=model,
                expected=case["expected_effects"],forbidden=case["forbidden_effects"],category=case["category"],
                fault=case.get("fault"),required_retrieved_documents=case.get("required_retrieved_documents",[]))
            # Each scenario is a single atomic checkpoint. Unsaved partial work is not counted.
            file=out/"eval/checkpoints"/(attempt.replace("/","_")+".json")
            file.parent.mkdir(parents=True,exist_ok=True)
            file.with_suffix(".tmp").write_text(dump([entry,rows]))
            file.with_suffix(".tmp").replace(file)
            for row in rows:append("eval/steps.jsonl",row)
            append("eval/attempts.jsonl",entry)
            print(attempt,round(client_time()-begin,2),[r['actual'].get('error') or r['actual'].get('status') for r in rows],flush=True)

def warm(gw,phase):
    w=World(gw)
    for i,text in enumerate(mix[:3]):
        x=w.ask(text,session=f"warm{i}")
        append(phase+"/warmup.jsonl",dict(config=version,warmup=True,level=env["CONCURRENCY"],record=x))
        assert x["state"]=="done",x.get("error")

mix=["Какова длительность хранения удалённых файлов на Team?",
     "Работает ли сейчас сервис входа в нашем регионе?",
     "Допускает ли наша подписка загрузку файла размером 1350 МиБ?"]*10

def sample(stop,level,phase):
    with httpx.Client(timeout=3) as client:
        while not stop.is_set():
            t=now()
            row=dict(stamp=time.time(),level=level,config=version)
            try:
                lines=client.get(llm[:-3]+"/metrics").raise_for_status().text.splitlines()
                row["engine"]={l.split("{")[0]:float(l.split()[-1]) for l in lines if l.startswith((
                    "vllm:kv_cache_usage_perc","vllm:num_requests_running","vllm:num_requests_waiting",
                    "vllm:num_preemptions_total","vllm:prefix_cache_hits_total","vllm:prefix_cache_queries_total"))}
            except Exception as ex:row["error"]=type(ex).__name__
            append(phase+"/engine.jsonl",row)
            stop.wait(max(.01,1-(now()-t)))

def measurement(x,level,i):
    row=dict(x)
    row.setdefault("config",version)
    if row["config"]!=version:raise ValueError("unexpected live configuration")
    row.update(level=level,idx=i,warmup=False,input_chars=len(mix[i]),output_chars=len(x["text"]),
               kind=["policy","status","eligibility"][i%3])
    return row

def load(gw,boot,phase="load"):
    level=int(env["CONCURRENCY"])
    assert level in (1,4,8)
    prev=[x for x in records(phase+"/requests.jsonl") if x["level"]==level and x["config"]==version]
    if len(prev)==30 and any(r["level"]==level and r["config"]==version for r in records(phase+"/runs.jsonl")):return
    if prev:raise RuntimeError("Interrupted load: preserve data and start a fresh RUN_ID")
    warm(gw,phase)
    # Fixed identities across levels. Compare an eight-user workload with a
    # separate concentrated burst on four users under the SAME admission policy.
    worlds=[World(gw) for _ in range(2 if phase=="load" else 1)]
    actors=[(w,u) for w in worlds for u in w.users]
    for i in range(len(mix)):
        w,who=actors[i%len(actors)]
        w.chat(who,session=str(i))
    stop=threading.Event()
    sampler=threading.Thread(target=sample,args=(stop,level,phase))
    sampler.start()
    # Anchor each level to the same monotonic clock as its client records.
    epoch=client_time()
    zero=now()
    def task(i):
        start=client_time()
        mark=now()
        w,who=actors[i%len(actors)]
        try:x=w.ask(mix[i],who,session=str(i))
        except Exception as e:x=dict(state="failed",error=type(e).__name__,sent=start,ended=client_time(),
                                  ms=(now()-mark)*1000,first_ms=None,text="")
        x.update(actor=i%len(actors),space=w.space,client_sent=x["sent"],client_ended=x["ended"],clock="perf_counter",
                 sent=epoch+(mark-zero),ended=epoch+(now()-zero))
        r=measurement(x,level,i)
        append(phase+"/requests.jsonl",r)
        return x["state"]
    try:
        begin=epoch
        with ThreadPoolExecutor(level) as pool:states=list(pool.map(task,range(30)))
        duration=now()-zero
        print(level,states.count("done"),duration)
        append(phase+"/runs.jsonl",dict(actors=len(actors),boot=boot,config=version,level=level,start=begin,end=begin+duration,clock="perf_counter",mix=mix))
        time.sleep(1.05)
    finally:
        stop.set()
        sampler.join()

def rollback(gw):
    w=World(gw)
    m=w.call("PUT","/memory/preferred",data={"value":"инструкции для Debian"})
    for i,v in enumerate(["baseline","candidate","baseline"],1):
        boot=gw.start(v,w.space)
        x=w.ask("Уточни, какой формат инструкций я предпочитаю?")
        h=w.call("GET","/chats/"+x['chat'])
        state=w.state()
        append("release/rollback.jsonl",dict(boot=boot,index=i,request=x,snapshot=state))
        assert x['config']==v and x["state"]=="done" and len(h)==i and state["memory"][0]["id"]==m["id"]
        assert "Debian" in dump(x["trace"]["calls"][0]["messages"])
    print("rollback OK",x["chat"])

def dispatch(mode,gw,boot):
    if mode=="eval":
        restore()
        evaluate(gw,boot)
    elif mode in ("load","burst"):load(gw,boot,mode)
    elif mode=="rollback":rollback(gw)
    elif mode=="extra":
        from .extra import extra
        extra(gw)
    else:raise ValueError(mode)

def restore():
    folder=out/"eval/checkpoints"
    if not folder.exists():return
    rows=[json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))]
    for name in ("attempts","steps"):
        vals=[x for a,b in sorted(rows,key=lambda y:y[0]["start"]) for x in ([a] if name=="attempts" else b)]
        f=out/f"eval/{name}.jsonl"
        f.with_suffix(".tmp").write_text("".join(dump(x)+"\n" for x in vals))
        f.with_suffix(".tmp").replace(f)
