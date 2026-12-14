from nimbus.core import *
from ops.setup import seed
import subprocess,sys,httpx,threading,signal
from concurrent.futures import ThreadPoolExecutor

# WSL can adjust its wall clock during a request. Anchor the whole process once.
_epoch, _anchor = time.time(), now()
def client_time():
    return _epoch+(now()-_anchor)

out=Path("artifacts")/env.get("RUN_ID","local")
def records(name):
    p=out/name
    return [json.loads(v) for v in p.read_text().splitlines() if v] if p.exists() else []
def save(name,value):
    p=out/name
    p.parent.mkdir(parents=True,exist_ok=True)
    s=json.dumps(value,ensure_ascii=False,indent=2,default=str) if not isinstance(value,str) else value
    p.write_text(s+"\n")
lock=threading.Lock()
def append(name,obj):
    with lock:
        p=out/name
        p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('a') as f:f.write(dump(obj)+"\n")

class Gateway:
    application="nimbus.agent:api"
    def __init__(self):
        self.proc=None
        self.addr="http://127.0.0.1:8123"
        self.http=httpx.Client(base_url=self.addr,timeout=100,trust_env=False)
    def start(self,config=version,space="bench"):
        self.stop()
        t=now()
        e=dict(env,CONFIG=config,RECOVER_SPACE=space)
        e.pop("PG_DESK",None)
        self.proc=subprocess.Popen([sys.executable,"-m","uvicorn",self.application,"--port","8123",
            "--host","127.0.0.1","--no-access-log","--log-level","warning"],env=e)
        for _ in range(160):
            if self.proc.poll() is not None:raise RuntimeError("gateway exited")
            try:
                info=self.http.get("/health").json()
                assert info["config"]==config and info['mock']==mock and info["llm"] and info["desk"] and info["index"]
                self.info=info
                return dict(pid=self.proc.pid,seconds=round(now()-t,4),**info)
            except httpx.HTTPError:time.sleep(.12)
        raise TimeoutError("gateway startup")
    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=15)

def ensure_real():
    if mock or llm!="http://llm:8000/v1" or model!="nimbus-local":raise RuntimeError("real local server required")
    r=httpx.get(llm+"/models").raise_for_status().json()["data"][0]
    assert r['id']==model and r["max_model_len"]==cfg["window"] and r.get("root")=="/model",r
    return r

class World:
    def __init__(self,gw,fault="",space=None):
        self.gw=gw
        self.space=space or uid()
        self.fault=fault
        self.chats={}
        self.proposals={}
        self.users={d["user_id"]:Identity(**d,space=self.space,fault=fault)
                    for d in json.loads(Path("config/identities.json").read_text())}
        seed(self.space)
    def headers(self,who):
        return {"authorization":"Bearer "+self.users[who].token,"x-space":self.space,
                "x-internal":env["INTERNAL_KEY"],"x-fault":self.fault}
    def call(self,op,path,who="alice",data=None,ok=True):
        res=self.gw.http.request(op,path,json=data,headers=self.headers(who))
        return res.raise_for_status().json() if ok else res
    def chat(self,who="alice",session="s1"):
        if (who,session) not in self.chats:self.chats[who,session]=self.call("POST","/chats",who,{})["id"]
        return self.chats[who,session]
    def get_trace(self,rid,wait=True):
        with db() as c:
            for _ in range(120):
                row=one(c,"select state,data from requests where id=%s",rid)
                if row and row["state"]!="running":return row["data"]
                if not wait:break
                time.sleep(.025)
        return {}
    def ask(self,text,who="alice",session="s1",key=None,cancel=False,started=None):
        chat=self.chat(who,session)
        key=key or uid()
        t0=client_time()
        start=now()
        a=dict(sent=t0,chat=chat,key=key,question=text,user=who,first_ms=None,text="",events=[],status=None)
        with self.gw.http.stream("POST",f"/chats/{chat}/messages",json=dict(text=text,key=key),headers=self.headers(who)) as response:
            a["status"]=response.status_code
            if response.is_success:
                for line in response.iter_lines():
                    if line.startswith("event: "):kind=line[7:]
                    if not line.startswith("data: "):continue
                    d=json.loads(line[6:])
                    if not a["events"] or a["events"][-1]!=kind:a['events'].append(kind)
                    if kind=="start":
                        a.update(d)
                        if started:started.set()
                    if kind=="proposal":
                        a["proposal"]=self.proposals["latest"]=d
                    if kind=="text":
                        if a["first_ms"] is None and d["text"].strip():a["first_ms"]=round((now()-start)*1000,3)
                        a["text"]+=d["text"]
                        if cancel and a["text"].strip():break
                    if kind=="end":a.update(d)
                if "request_id" not in a:
                    a.update(state="failed",error="missing_start")
            else:
                # A pre-stream refusal is a completed HTTP result without an SSE trace.
                response.read()
                try:detail=response.json().get("detail")
                except (ValueError,AttributeError):detail=None
                a.update(state="error",error=detail if isinstance(detail,str) else f"http_{response.status_code}",
                         retry_after=response.headers.get("Retry-After"))
        a.update(ended=client_time(),ms=round(1000*(now()-start),3))
        if "request_id" in a:
            a["trace"]=self.get_trace(a["request_id"])
            a['state']=a["trace"].get("state","missing")
        return a
    def confirm(self,key,proposal="latest",who="alice",session="s1",chat=None):
        p=self.proposals[proposal]
        payload=dict(key=key,**{k:p[k] for k in ["proposal_id","revision","digest"]})
        res=self.call("POST",f"/chats/{chat or self.chat(who,session)}/confirm",who,payload,False)
        data=res.json()
        return dict(status=res.status_code,**data,trace=self.get_trace(data["request_id"]) if "request_id" in data else {})
    def state(self):
        pat=self.space+":%"
        with db("desk") as c:
            tickets=many(c,"select body,proposal,rev from tickets where space=%s and proposal is not null",self.space)
            calls=many(c,"select rid,owner,name,args,allowed,outcome from audit where owner like %s order by id",pat)
        with db() as c:
            return dict(tickets=tickets,audit=calls,
              memory=many(c,"select * from memories where owner like %s",pat),
              proposals=many(c,"select * from proposals where owner like %s",pat),
              history=many(c,"select m.* from messages m join chats h on h.id=m.chat where h.owner like %s order by seq",pat))

def docs():return [json.loads(x) for x in Path("data/knowledge.jsonl").read_text().splitlines()]
def all_sources(trace):return [r for s in trace.get('search',[]) for r in s["ranked"][:3]]
def called(a):return [i['name'] for i in a.get("trace",{}).get("tools",[]) if i["state"]=="done"]
