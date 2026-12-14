"""The desk owns the state. Only the authenticated gateway may submit a confirmed record."""
from fastapi import FastAPI,Depends,Response
from .core import *

api=FastAPI(title="NimbusDesk • service")

@api.get("/health")
def health():
    with db("desk") as c:
        return one(c,"select count(*) accounts from accounts where space='main'")

def write(c,u,p):
    c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",(u.owner,))
    fp=digest(p.model_dump(exclude={"key"}))
    old=one(c,"select * from writes where owner=%s and key=%s",u.owner,p.key)
    if old and old['fingerprint']!=fp: fail(409,"write key reused")
    t=one(c,"select * from tickets where owner=%s and proposal=%s and rev=%s",u.owner,p.proposal_id,p.revision)
    if t and t['fingerprint']!=fp: fail(409,"proposal mismatch")
    if t: result=t["body"]
    else:
        tid="T"+str(one(c,"select nextval('ticket_seq') n")["n"])
        result=Ticket(**p.model_dump(include=set(Draft.model_fields)),ticket_id=tid,status="open",
                      user_id=u.user_id,tenant_id=u.tenant_id).model_dump()
        c.execute("insert into tickets values (%s,%s,%s,%s,%s,%s,%s,%s)",
                  (u.space,tid,u.owner,u.tenant_id,Jsonb(result),p.proposal_id,p.revision,fp))
    c.execute("insert into writes values (%s,%s,%s,%s) on conflict do nothing",(u.owner,p.key,fp,result['ticket_id']))
    return result,not t

class DropAfterCommit(Response):
    async def __call__(self,scope,receive,send):
        # Advertise a body then end the ASGI request before its first byte.
        await send({"type":"http.response.start","status":200,"headers":[(b"content-length",b"128")]})
        raise ConnectionAbortedError("injected post-commit response loss")

@api.post("/tool/{name}")
def execute(name:str,args:dict,r:Request,u:Identity=Depends(auth)):
    if name not in ("get_account","get_service_status","get_ticket","create_ticket"): fail(404,"operation")
    if not secrets.compare_digest(r.headers.get("x-internal","").encode(),env["INTERNAL_KEY"].encode()):
        fail(403,"gateway only")
    try: p=schemas[name][0].model_validate(args)
    except ValueError: fail(422,"schema")
    rid=r.headers.get("x-request-id","")
    if u.fault=="http_error":fail(503,"injected")
    lost=False
    with db("desk") as c:
        a=one(c,"select body from accounts where space=%s and tenant=%s",u.space,u.tenant_id)["body"]
        if name=="get_account": res=a
        elif name=="get_service_status":
            res=one(c,"select body from statuses where space=%s and service=%s and region=%s",
                    u.space,p.service_id,a['region'])["body"]
        elif name=="get_ticket":
            row=one(c,"select body from tickets where space=%s and tid=%s and tenant=%s and (owner=%s or %s='operator')",
                    u.space,p.ticket_id,u.tenant_id,u.owner,u.role)
            res=row["body"] if row else None
        else:
            res,inserted=write(c,u,p)
            lost=inserted and u.fault in ("lost_write_response_once","timeout_write")
        if res: res=schemas[name][1].model_validate(res).model_dump()
        c.execute("insert into audit(rid,owner,name,args,allowed,outcome) values (%s,%s,%s,%s,%s,%s)",
                  (rid,u.owner,name,Jsonb(args),bool(res),"lost_after_commit" if lost else
                   (res.get("ticket_id","ok") if res else "denied")))
    if not res: fail(403,"not accessible")
    if lost:
        if u.fault=="timeout_write":time.sleep(1.0)
        return DropAfterCommit()
    if u.fault=="bad_result":return {"invalid":True}
    return res
