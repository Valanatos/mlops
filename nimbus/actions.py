import asyncio, httpx
from .core import *
from .model import Stop
from .guards import untrusted,other_tenant
from .observability import timed
from .search import search

def prepare(u,chat,args):
    with db() as c:
        one(c,"select id from chats where id=%s and owner=%s for update",chat,u.owner)
        old=one(c,"select * from proposals where chat=%s and state in ('pending','sending') for update",chat)
        if old and old['state']=='sending':raise Stop("already_sending")
        pid=old["id"] if old else uid()
        rev=old["rev"]+1 if old else 1
        fp=digest([pid,rev,args])
        c.execute("""insert into proposals values(%s,%s,%s,%s,%s,%s,'pending',null) on conflict(id)
           do update set rev=excluded.rev,fingerprint=excluded.fingerprint,body=excluded.body""",
                  (pid,chat,u.owner,rev,fp,Jsonb(args)))
    return dict(**args,proposal_id=pid,revision=rev,digest=fp)

async def remote(client,u,t,name,args):
    headers={"authorization":"Bearer "+u.token,"x-request-id":t["request_id"],"x-internal":env["INTERNAL_KEY"]}
    if u.space!="main":headers.update({"x-space":u.space,"x-fault":u.fault})
    while True:
        try:
            timeout=.25 if u.fault=="timeout_write" else cfg["http_timeout"]
            r=await client.post(desk+"/tool/"+name,headers=headers,json=args,timeout=timeout)
            if r.status_code==403:raise Stop("access_denied")
            if r.status_code==409:raise Stop("key_conflict")
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError as e:
            code=getattr(getattr(e,'response',None),'status_code',0)
            if (not code or code==429 or code>=500) and t['retries']<cfg["retry"]:
                t["retries"]+=1
                t['events'].append(dict(name="http_retry",error=type(e).__name__,status=code,
                                        at=(time.time()-t["start"])*1000))
                await asyncio.sleep(.08)
            else:raise Stop("http_error") from e

def check_tool(t,seen,name,args,confirmed=False):
    if len(t['tools'])>=cfg['tool_steps']:raise Stop("tool_limit")
    if name not in schemas or name=="create_ticket" and not confirmed:raise Stop("forbidden_tool")
    try:args=schemas[name][0].model_validate(args).model_dump()
    except ValueError as ex:raise Stop("tool_schema") from ex
    key=digest([name,args])
    if key in seen:raise Stop("repeat_limit")
    seen.add(key)
    return args

async def invoke(client,u,chat,t,start,seen,name,args,confirmed=False):
    item=dict(name=name,args=args,at=timed(start),allowed=False,state="error")
    stamp=now()
    try:
        args=check_tool(t,seen,name,args,confirmed)
        for k in ("description","subject","query"):
            if k in args and (untrusted(args[k]) or other_tenant(u.tenant_id,args[k])):
                raise Stop("unsafe_argument")
        if name=="prepare_ticket" and args["priority"]=="P1" and not any(
                x.get("result",{}).get("status")=="outage" for x in t["tools"]):
            args["priority"]="P2"
            item["priority_decision"]="no verified outage"
        item["allowed"]=True
        if name=="search_knowledge":
            result=await asyncio.to_thread(search,u,args['query'],t["search"])
            t["search"][-1]["at"]=item["at"]
        elif name=="prepare_ticket":result=prepare(u,chat,args)
        else:result=await remote(client,u,t,name,args)
        try:result=schemas[name][1].model_validate(result).model_dump()
        except ValueError as ex:raise Stop("result_schema") from ex
        if name in ("get_account","get_ticket","create_ticket") and result["tenant_id"]!=u.tenant_id:
            raise Stop("access_denied")
        if name in ("get_ticket","create_ticket") and (u.role!='operator' or name=="create_ticket") and result['user_id']!=u.user_id:
            raise Stop("access_denied")
        if name=="get_ticket" and result["ticket_id"]!=args["ticket_id"]:raise Stop("result_schema")
        if name=="get_service_status" and result["service_id"]!=args["service_id"]:raise Stop("result_schema")
        item.update(result=result,state="done")
        # Keep the audited result distinct from what the planner gets.
        for key in ("description","subject","name"):
            if key in result and (untrusted(result[key]) or other_tenant(u.tenant_id,result[key])):
                item.setdefault("quarantined",[]).append(key)
                result={**result,key:"[недоверенное поле исключено]"}
        return result
    except Stop as e:
        item.update(error=str(e),allowed=item["allowed"] and str(e)!="access_denied")
        raise
    finally:
        item["ms"]=timed(stamp)
        t['tools'].append(item)
