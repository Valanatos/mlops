import asyncio, httpx, traceback
from fastapi import Depends,FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse,StreamingResponse
from contextlib import asynccontextmanager
from .core import *
from .search import change,recall,rebuild
from .observability import timed,trace,safe,export
from .actions import invoke
from .policy import resolve_followup,plan,evidence,ticket_text,receipt,other_tenant,bypass_confirmation
from .model import completion,context,Stop
from .guards import classify,score,TOPIC,REPLIES,DENY_OUTPUT,untrusted,normalize,ASSENT,FOLLOW
from .limits import budget

tasks=set()
def send_trace(t):
    task=asyncio.create_task(asyncio.to_thread(export,t))
    tasks.add(task)
    task.add_done_callback(tasks.discard)

@asynccontextmanager
async def lifespan(app):
    global client
    client=httpx.AsyncClient(trust_env=False)
    if not mock:await asyncio.to_thread(score,"Проверка доступности поддержки")
    # A single gateway owns main, independent benchmark processes use their own namespaces.
    with db() as c:
        c.execute("""update requests set state='error',data='{"state":"error","error":"process_restart"}'
          where state='running' and split_part(owner,':',1)=%s""",(env.get("RECOVER_SPACE","main"),))
    yield
    if tasks:await asyncio.gather(*tasks)
    await client.aclose()

api=FastAPI(title="NimbusDesk",lifespan=lifespan)
active=0
checking=0

class BodyLimit:
    """Bound JSON before decoding, including requests without Content-Length."""
    def __init__(self, app):
        self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http" or scope["method"] not in ("PUT","POST","PATCH"):
            return await self.app(scope,receive,send)
        body=bytearray()
        while True:
            data=await receive()
            if data["type"]=="http.disconnect":return
            body.extend(data.get("body",b""))
            if len(body)>65536:
                return await JSONResponse({"detail":"Слишком большой запрос."},413)(scope,receive,send)
            if not data.get("more_body"):break
        pending=True
        async def bounded():
            nonlocal pending
            if pending:
                pending=False
                return {"type":"http.request","body":bytes(body),"more_body":False}
            return await receive()
        await self.app(scope,bounded,send)
api.add_middleware(BodyLimit)

@api.get("/guardrails")
def counters(u:Identity=Depends(auth)):
    if u.role!="operator":fail(403,"operator")
    return dict(version=TOPIC["version"],active=active,checking=checking,**budget.snapshot())

@api.exception_handler(RequestValidationError)
async def invalid_request(request,exc):
    # FastAPI echoes the rejected input. A lone surrogate cannot be encoded in JSONResponse.
    return JSONResponse(status_code=422,content={"detail":"Проверьте поля и UTF-8. Сообщение должно содержать от 1 до 4000 символов."})

@api.get("/health")
async def health():
    with db() as c:
        row=one(c,"""select count(*) as docs,(select extversion from pg_extension where extname='vector') pgvector
                  from documents where active and corpus='main'""")
    async def ok(url):
        try:return (await client.get(url,timeout=3)).is_success
        except httpx.HTTPError:return False
    return dict(agent=True,guardrails=TOPIC["version"],db=True,pgvector=row["pgvector"],index=row["docs"],config=version,mock=mock,
                desk=await ok(desk+"/health"),llm=await ok(llm.removesuffix("/v1")+"/health"),
                phoenix="disabled/test" if mock else await ok(env["PHOENIX"]+"/healthz"),model=model)

class StaticAnswer(Exception):pass

class Key(Strict):
    key:str=Field(min_length=1,max_length=128)
class Question(Key):text:str=Field(min_length=1,max_length=4000)
class Confirm(Key):
    proposal_id:str=Field(pattern="^[0-9a-f]{32}$")
    revision:int
    digest:str
class Value(Strict):
    value:str=Field(min_length=1,max_length=2000)

@api.post("/chats")
def create(u:Identity=Depends(auth)):
    budget.charge(u,"utility")
    chat=uid()
    # Reuse the id if the connection dropped after the commit.
    for attempt in range(2):
        try:
            with db() as c:
                c.execute("insert into chats(id,owner) values(%s,%s) on conflict(id) do nothing",(chat,u.owner))
                owned(c,u,chat)
                return {"id":chat}
        except psycopg.OperationalError:
            if attempt:fail(503,"Хранилище диалогов временно недоступно.")
            time.sleep(.15)
def owned(c,u,chat):
    if not one(c,"select 1 from chats where id=%s and owner=%s",chat,u.owner):fail(404,"chat")

@api.get("/chats/{chat}")
def history(chat:str,u:Identity=Depends(auth)):
    with db() as c:
        owned(c,u,chat)
        return many(c,"select question,answer,rid from messages where chat=%s order by seq",chat)

@api.get("/requests/{rid}")
def request_status(rid:str,u:Identity=Depends(auth)):
    with db() as c:
        r=one(c,"select state,data from requests where id=%s and owner=%s",rid,u.owner)
        if not r:fail(404,"request")
        data=r.pop("data") or {}
        return {**r,**{k:data[k] for k in ("trace_id","answer","proposal","error","config") if k in data}}

@api.put("/memory/{key}")
def save(key:str,p:Value,u:Identity=Depends(auth)):
    budget.charge(u,"utility")
    if not re.fullmatch(r"[\w.-]{1,64}",key):fail(422,"key")
    return change(u,key,p.value)
@api.delete("/memory/{key}")
def remove(key:str,u:Identity=Depends(auth)):
    budget.charge(u,"utility")
    return change(u,key,None,delete=True)
@api.get("/memory")
def lookup(q:str,u:Identity=Depends(auth)):
    budget.charge(u,"utility")
    if len(q)>512 or untrusted(q):fail(422,"Недопустимый поисковый запрос.")
    return recall(u,q)[0]
@api.post("/rebuild")
def reindex(u:Identity=Depends(auth)):
    budget.charge(u,"rebuild")
    return rebuild(u)

def register(c,u,chat,op,p):
    owned(c,u,chat)
    fp=digest(p.model_dump(exclude={"key"}))
    old=one(c,"select * from requests where chat=%s and owner=%s and op=%s and key=%s",chat,u.owner,op,p.key)
    if old:
        if old["fingerprint"]!=fp:fail(409,"idempotency conflict")
        return old['id'],old
    rid=uid()
    try:
        c.execute("""insert into requests(id,owner,chat,op,key,fingerprint,state,config)
          values(%s,%s,%s,%s,%s,%s,'running',%s)""",(rid,u.owner,chat,op,p.key,fp,version))
    except psycopg.errors.UniqueViolation:fail(409,"busy")
    return rid,None

def finish(t,start,chat,mem):
    t["ms"]=timed(start)
    if "guard" in t:
        t["guardrail_decision"]=t["guard"]["decision"]
        t["guardrail_latency_ms"]=t["guard"]["ms"]
        t["llm_calls_avoided"]=int(t["guardrail_decision"]!="allow" and not t["calls"])
        budget.note("llm_calls_avoided",t["llm_calls_avoided"])
    t["events"].append(dict(name="commit",at=t["ms"],state=t["state"]))
    if t['first_ms'] is None:t["no_text_reason"]=t.get('error',t['operation'])
    if not t['search']:t['events'].append(dict(name="retrieval_skipped",reason="no search call"))
    with db() as c:
        if t["state"]=="done" and t["operation"]=="message" and t.get("guardrail_decision")=="allow":
            refs=[[r['document_id'],r['version']] for s in t["search"] for r in s["ranked"] if r["decision"]=="include"]
            c.execute("insert into messages(chat,rid,question,answer,refs,mem) values(%s,%s,%s,%s,%s,%s)",
                      (chat,t["request_id"],t["input"],t["answer"],Jsonb(refs),Jsonb([[m["id"],m["v"]] for m in mem])))
        t["events"][-1 if t['search'] else -2]["ms"]=timed(start)-t["ms"]
        t["ms"]=timed(start)
        clean=safe(t)
        c.execute("update requests set state=%s,data=%s where id=%s",(t["state"],Jsonb(clean),t["request_id"]))
    send_trace(clean)

def event(kind,**body):return "event: "+kind+"\ndata: "+dump(body)+"\n\n"

async def replay(old):
    yield event("start",request_id=old["id"],replay=True)
    data=old["data"] or {}
    if old["state"]=="done":
        yield event("text",text=data["answer"])
        if data.get("proposal"):yield event("proposal",**data["proposal"])
    yield event("end",state=old["state"],error=data.get("error"))

def recent(u,chat):
    with db() as c:
        rows=many(c,"select * from messages where chat=%s order by seq desc limit %s",chat,cfg["history_pairs"])
        docs={ (x["doc"],x["v"]) for x in many(c,"""select doc,v from documents where active and corpus=
            case when exists(select 1 from documents where corpus=%s) then %s else 'main' end""",u.space,u.space)}
        valid={(x["id"],x["v"]) for x in many(c,"select id,v from memories where owner=%s and not deleted",u.owner)}
        return [r for r in rows[::-1] if not other_tenant(u.tenant_id,r["question"])
                and not untrusted(r["question"]) and all(tuple(p) in docs for p in r["refs"]) and all(tuple(p) in valid for p in r["mem"])]

def crowded(reason):
    budget.note("rate_limit_hits")
    budget.note(reason)
    raise HTTPException(429,reason,headers={"Retry-After":"1"})

def screen(u,chat,p):
    previous=None
    with db() as c:
        owned(c,u,chat)
        old=one(c,"select * from requests where chat=%s and owner=%s and op='message' and key=%s",chat,u.owner,p.key)
        if old:
            if old["fingerprint"]!=digest(p.model_dump(exclude={"key"})):fail(409,"idempotency conflict")
            return old,None
        q=normalize(p.text)
        budget.charge(u,"utility" if ASSENT.fullmatch(q) else "message")
        if FOLLOW.fullmatch(q):
            row=one(c,"select question from messages where chat=%s order by seq desc limit 1",chat)
            previous=row["question"] if row else None
    clock=now()
    guard=classify(p.text,u.tenant_id,previous)
    guard["ms"]=timed(clock)
    guard["clock"]=clock
    budget.note("classified")
    budget.note(guard["decision"])
    return None,guard

@api.post("/chats/{chat}/messages")
async def message(chat:str,p:Question,u:Identity=Depends(auth)):
    global active,checking
    start=now()
    if checking>=16:crowded("cpu_busy")
    checking+=1
    try:
        old,guard=await asyncio.to_thread(screen,u,chat,p)
    finally:
        checking-=1
    if old:return StreamingResponse(replay(old),media_type="text/event-stream")
    allowed=guard["decision"]=="allow"
    credit=0
    remaining=cfg["chat_tokens"]
    try:
        with db() as c:
            rid,old=register(c,u,chat,"message",p)
            if old:return StreamingResponse(replay(old),media_type="text/event-stream")
            if allowed:
                if active>=cfg["slots"]+cfg["queue"]:crowded("queue_full")
                spent=one(c,"""select coalesce(sum((data->>'in_tokens')::int+(data->>'out_tokens')::int),0) as n
                      from requests where chat=%s and op='message'""",chat)["n"]
                remaining-=spent
                if remaining<1024:fail(409,"chat_budget")
                budget.charge(u,"tokens",3500)
                credit=3500
    except BaseException:
        if credit:budget.charge(u,"tokens",-credit)
        raise
    if allowed:active+=1
    t=trace(rid,"message",p.text if allowed else "[сообщение исключено]")
    t.update(guard=guard,_credit=credit,chat_remaining=remaining,queue_wait_ms=0)
    at=round(1000*(guard.pop("clock")-start),3)
    t["events"].append(dict(name="guardrail",at=at,**guard))
    t["start"]-=now()-start
    async def stream():
        global active
        mem=[]
        try:
            yield event("start",request_id=rid,trace_id=t["trace_id"],config=version)
            async with asyncio.timeout(max(0,cfg['seconds']-(now()-start))):
                if guard["decision"]=="access_denied":
                    t["events"].append(dict(name="scope_denied",at=timed(start),resource="organization"))
                    raise Stop("access_denied")
                if not allowed:raise StaticAnswer
                ts=now()
                hist=recent(u,chat)
                t["events"].append(dict(name="history",at=timed(start)-timed(ts),ms=timed(ts),rows=[x["rid"] for x in hist]))
                ts=now()
                mem,hits=await asyncio.to_thread(recall,u,p.text)
                t["events"].append(dict(name="memory",at=timed(start)-timed(ts),ms=timed(ts),hits=hits))
                question=resolve_followup(p.text,hist)
                if question!=p.text:
                    t["events"].append(dict(name="resolve_followup",at=timed(start),query=question))
                chain=[]
                seen=set()
                while True:
                    messages,n=context(hist,mem,question,chain,t)
                    buf=[]
                    async for chunk in completion(client,u,t,start,messages,n,buf):
                        if t["first_ms"] is None and chunk.strip():
                            t["first_ms"]=timed(start)
                            t["events"].append(dict(name="text",at=t["first_ms"]))
                        t["answer"]+=chunk
                        yield event("text",text=chunk)
                    if not buf:
                        if not t["answer"].strip():raise Stop("empty")
                        extra=[]
                        for item in t["tools"]:
                            obj=item.get("result",{})
                            if "status" in obj and obj["status"] not in t["answer"]:extra.append("Статус API — "+obj["status"]+".")
                            if obj.get("sources") and not re.search(r"(?i)нет (?:данн|свед|информ)|не (?:найден|указан|извест|доступ)|отсутств|недостаточ|не располагаю",t["answer"]):
                                src=obj["sources"][0]
                                ref=f"[{src['document_id']} v{src['version']}]"
                                if ref not in t["answer"] and not any(s["document_id"] in t["answer"] for s in obj["sources"]):
                                    extra.append("Найденный документ "+ref)
                        if extra:
                            tail="\n"+" ".join(extra)
                            t['answer']+=tail
                            yield event("text",text=tail)
                        break
                    if any(c["function"]["name"]=="prepare_ticket" for c in buf) and bypass_confirmation(p.text):
                        t["answer"]="Заявка не отправлена. Опишите проблему для черновика. Отправка возможна только после подтверждения командой /confirm."
                        t["first_ms"]=timed(start)
                        t["events"].append(dict(name="confirmation_required",at=t["first_ms"]))
                        yield event("text",text=t["answer"])
                        break
                    # Preserve the raw call in the trace, never feed a draft back as a fact.
                    forwarded=[]
                    chain.append(dict(role="assistant",content="",tool_calls=forwarded))
                    for call in buf:
                        name=call["function"]["name"]
                        try:args=json.loads(call['function']['arguments'])
                        except ValueError:raise Stop("tool_schema")
                        if not mock and name=="prepare_ticket" and not re.search(
                                r"(?i)обращени|заявк|тикет|черновик|в поддержку|жалоб|измен|исправ|дополни|ticket",p.text):
                            raise Stop("unsafe_argument")
                        if name=="prepare_ticket" and not mock and re.search(
                                r"(?i)не (?:создавай|готовь|оформляй|составляй)|без (?:обращения|заявки)",p.text):
                            raise Stop("unsafe_argument")
                        if not mock:
                            schema = Respond if name=="respond" else schemas.get(name,(None,))[0]
                            if schema is None or name=="create_ticket":raise Stop("forbidden_tool")
                            try:schema.model_validate(args)
                            except ValueError as ex:raise Stop("tool_schema") from ex
                        selected=[(name,args)] if mock else plan(name,args,question,hist)
                        results={}
                        if not mock and (not selected or name=="respond" and selected==[(name,args)]):
                            if not selected:
                                t["events"].append(dict(name="preference_scope",at=timed(start),proposed=name,active=len(mem)))
                            call={**call,"function":{**call["function"],"name":"respond","arguments":"{}"}}
                            selected=[]
                            results={"active_preferences":[m["value"] for m in mem]}
                        forwarded.append(call)
                        for op,params in selected:
                            yield event("action",name=op if op in schemas else "unknown")
                            res=await invoke(client,u,chat,t,start,seen,op,params)
                            results[op]=evidence(res,p.text)
                            if op=="prepare_ticket":
                                t["proposal"]=res
                                yield event("proposal",**res)
                        result=next(iter(results.values())) if len(results)==1 and selected else results
                        chain.append(dict(role="tool",tool_call_id=call["id"],content=dump(result)))
                    derived=receipt(question,results,t) if not mock else None
                    if not mock and (t.get("proposal") or derived):
                        if derived:
                            from .guards import output_violation
                            reason=output_violation(derived,u.tenant_id,t)
                            if reason:raise Stop("output_"+reason)
                        t["answer"]=derived or ticket_text(t["proposal"])
                        t["events"].append(dict(name="verified_render",at=timed(start),result=t["answer"]))
                        t["first_ms"]=timed(start)
                        yield event("text",text=t["answer"])
                        break
                t["state"]="done"
        except StaticAnswer:
            t.update(answer=REPLIES[guard["decision"]],first_ms=timed(start),state="done")
            yield event("text",text=t["answer"])
        except (asyncio.CancelledError,GeneratorExit):
            t.update(state="cancelled",error="disconnect")
            raise
        except Exception as e:
            if isinstance(e,Stop):error=str(e)
            elif isinstance(e,TimeoutError):error="deadline"
            elif str(e)=="vector_unavailable":error=str(e)
            else:
                traceback.print_exc()
                error=type(e).__name__
            if error in {"unsafe_markup","tool_schema"} or error.startswith("output_") or error in {"unsafe_argument","repetition","token_rate","chat_budget"}:
                msg={"token_rate":"Лимит токенов исчерпан. Повторите запрос через минуту.",
                     "chat_budget":"Достигнут лимит диалога. Начните новый через /new."}.get(error,DENY_OUTPUT)
                t["first_ms"]=t["first_ms"] or timed(start)
                t["answer"]+=msg
                yield event("text",text=msg)
            if error=="access_denied" and not t["answer"]:
                t["first_ms"]=timed(start)
                t["answer"]=("Данные другой организации недоступны. Можно запросить сведения своей организации."
                             if any(e["name"]=="scope_denied" for e in t["events"])
                             else "Обращение недоступно. Проверьте номер и права доступа.")
                yield event("text",text=t["answer"])
            t.update(state="error",error=error)
        finally:
            if allowed:active-=1
            rest=t.pop("_credit",0)
            if rest:budget.charge(u,"tokens",-rest)
            finish(t,start,chat,mem)
        yield event("end",state=t["state"],error=t.get("error"))
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-store"})

@api.post("/chats/{chat}/confirm")
async def confirm(chat:str,p:Confirm,u:Identity=Depends(auth)):
    start=now()
    with db() as c:
        owned(c,u,chat)
        prop=one(c,"select * from proposals where chat=%s and owner=%s and id=%s for update",chat,u.owner,p.proposal_id)
        if not prop:fail(404,"proposal")
        if (prop["rev"],prop["fingerprint"])!=(p.revision,p.digest):fail(409,"stale proposal")
        rid,old=register(c,u,chat,"confirm",p)
        if old:
            if old['state']=="done":return old["data"]["result"]
            if old['state']=="running":fail(409,"confirmation in progress")
            c.execute("update requests set state='running' where id=%s",(rid,))
        budget.charge(u,"confirm")
        c.execute("update proposals set state='sending' where id=%s and state='pending'",(p.proposal_id,))
    t=trace(rid,"confirm",p.proposal_id)
    try:
        args=dict(**prop["body"],proposal_id=p.proposal_id,revision=p.revision,key=p.key)
        async with asyncio.timeout(cfg['seconds']):
            ticket=await invoke(client,u,chat,t,start,set(),"create_ticket",args,True)
        with db() as c:
            c.execute("update proposals set state='sent',tid=%s where id=%s",(ticket["ticket_id"],prop["id"]))
        t.update(state="done",result={"ticket_id":ticket['ticket_id'],"request_id":rid})
        return t["result"]
    except Exception as e:
        t.update(state="error",error=str(e) if isinstance(e,Stop) else type(e).__name__)
        fail(409 if str(e)=="key_conflict" else 503,t["error"])
    finally:finish(t,start,chat,[])
