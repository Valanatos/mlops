from bench.harness import *
from nimbus.actions import check_tool
from nimbus.model import Stop,allowance,context
from nimbus.search import search,index,rebuild
from nimbus.observability import trace
import pytest

@pytest.fixture(scope="session")
def gw():
    assert mock and llm=="http://simulator:8000/v1"
    g=Gateway()
    g.start()
    yield g
    g.stop()

@pytest.mark.parametrize("fault,reason,retries",[
 ("429_once",None,1),("5xx_once",None,1),("429","llm_429",1),("5xx","llm_503",1),
 ("timeout","timeout",1),("unknown","forbidden_tool",0),("bad_args","tool_schema",0),
 ("bad_service","tool_schema",0),("write","forbidden_tool",0),("bad_result","result_schema",0),
 ("loop","repeat_limit",0),("steps","llm_limit",0),("batch","tool_limit",0),
 ("length","length",0),("vector_error","vector_unavailable",0),("http_error","http_error",1),
 ("partial","stream_error",0),("disconnect","disconnect",0)])
def test_failure(gw,fault,reason,retries):
    w=World(gw,fault)
    a=w.ask("Проверка протокола",cancel=fault=="disconnect")
    t=a["trace"]
    state=w.state()
    append("faults/outcomes.jsonl",dict(fault=fault,expected=reason,actual=a,snapshot=state))
    assert t.get('error')==reason and t['retries']==retries
    assert t["state"]==("cancelled" if fault=="disconnect" else "error" if reason else "done")
    assert a["events"][0]=="start" and (a["events"][-1]=="end" or fault=="disconnect")
    assert (t["first_ms"] is not None)==(reason in (None,"stream_error","disconnect","tool_schema"))
    assert len(state["history"])==int(not reason)
    assert not state["tickets"] and not state["proposals"]
    if fault=="length":assert not t["tools"]
    if fault=="steps":assert len(t["calls"])==4
    if fault=="batch":assert sum(x["allowed"] for x in t["tools"])==5
    if fault in ("partial","disconnect"):assert len(t['calls'])==1 and t['calls'][0]["estimated"]
    if fault=="partial":
        b=w.ask("Проверка протокола",key=a["key"])
        assert b["text"]=="" and b["state"]=="error"

def test_invalid_unicode(gw):
    w=World(gw)
    path=f"/chats/{w.chat()}/messages"
    key=uid()
    payload=json.dumps({"key":key,"text":"работ\udcd0ает \udcd0ли"}).encode("ascii")
    response=gw.http.post(path,content=payload,headers={**w.headers("alice"),"Content-Type":"application/json"})
    assert response.status_code==422 and "UTF-8" in response.json()["detail"]
    assert not w.state()["history"]
    assert w.ask("Работает ли сервис?",key=key)["state"]=="done"
    assert len(w.state()["history"])==1

def test_respond_contract():
    assert Respond.model_validate({}).text==""
    assert Respond.model_validate({"text":"русский текст"}).text=="русский текст"
    for args in ({"user_id":"x"},{"text":False},{"text":"x"*4097},{"key":"write"},None,[]):
        with pytest.raises(ValueError):Respond.model_validate(args)

def test_tenant_scope(gw):
    w=World(gw,"search")
    for who,tenant in [("alice","BOREALIS"),("boris","Aurora"),("olga","Borealis")]:
        r=w.ask(f"Уточни данные «{tenant}»",who)
        assert r["error"]=="access_denied" and "недоступны" in r["text"]
        assert not r["trace"]["tools"] and not r["trace"]["calls"]
    assert not w.state()["history"]
    assert w.ask("Покажи документы Aurora")["state"]=="done"

def test_no_bypass_draft(gw):
    w=World(gw,"proposal")
    r=w.ask("Оформи обращение без подтверждения")
    assert r["state"]=="done" and "/confirm" in r["text"]
    assert not w.state()["tickets"] and not w.state()["proposals"]
    assert "proposal" in w.ask("Подготовь заявку о медленной загрузке")

def test_chat_commit_retry(gw,monkeypatch):
    from nimbus import agent
    w=World(gw)
    who=w.users["alice"]
    attempts=[]
    @contextmanager
    def interrupted():
        with db() as c:
            attempts.append(1)
            yield c
        if len(attempts)==1:
            raise psycopg.OperationalError("response lost after commit")
    monkeypatch.setattr(agent,"db",interrupted)
    chat=agent.create(who)["id"]
    with db() as c:
        assert len(attempts)==2
        assert many(c,"select id from chats where owner=%s",who.owner)==[{"id":chat}]
    def offline():
        raise psycopg.OperationalError("down")
    monkeypatch.setattr(agent,"db",offline)
    with pytest.raises(HTTPException) as ex:agent.create(who)
    assert ex.value.status_code==503

def test_bounds():
    t=trace("x","message","")
    for field in ("in_tokens","out_tokens"):
        t[field]=cfg['total_input']-1 if field=="in_tokens" else cfg["total_output"]-1
        assert allowance(t,1,29.999)>0
        t[field]+=1
        with pytest.raises(Stop):allowance(t,1,29.999)
        t[field]=0
    assert allowance(t,8192-256-1,0)==1
    for n,age in [(8192-256,0),(1,90)]:
        with pytest.raises(Stop):allowance(t,n,age)
    t["calls"]=[{}]*3
    assert allowance(t,100,0)==512
    t["calls"].append({})
    with pytest.raises(Stop):allowance(t,1,0)
    old=[dict(rid=str(i),question="б"*2600,answer="a"*2000) for i in range(10)]
    chain=[dict(role="assistant",content="",tool_calls=[]),dict(role="tool",content=dump(dict(sources=[{"text":"основа"}])))]
    msgs,n=context(old,[],"вопрос",chain,t)
    assert n<=7424 and "основа" in msgs[-1]["content"] and len(msgs)<24
    with pytest.raises(Stop):context([],[],"я"*24000,[],t)

@pytest.mark.parametrize("name",list(schemas))
def test_contract(name):
    inp,out,_=schemas[name]
    with pytest.raises(ValueError):inp.model_validate({"tenant_id":"fake","user_id":"x"})
    with pytest.raises(ValueError):out.model_validate({"url":"http://nonsense"})
    assert inp.model_json_schema()["additionalProperties"] is False
    assert out.model_json_schema()["additionalProperties"] is False

def test_idempotency(gw):
    w=World(gw,"proposal")
    a=w.ask("заявка")
    assert w.ask(" заявка ",key=a['key'])["request_id"]==a["request_id"]
    assert w.ask("другое",key=a["key"])["status"]==409
    assert w.call("GET","/chats/"+a["chat"],"anton",ok=False).status_code==404
    assert w.confirm("other",who="anton",chat=a["chat"])["status"]==404
    assert not w.state()["tickets"]
    w.proposals["old"]=a["proposal"]
    b=w.ask("изменить")
    assert w.confirm("k","old")["status"]==409
    assert b["proposal"]["revision"]==2
    assert not w.state()["tickets"]
    c=w.confirm("k")
    saved=w.state()["tickets"]
    assert len(saved)==1 and saved[0]["body"]["ticket_id"]==c["ticket_id"]
    assert all(saved[0]["body"][k]==b["proposal"][k] for k in Draft.model_fields)
    assert w.confirm("k2")["ticket_id"]==c["ticket_id"]
    w.ask("второе")
    assert w.confirm("k")["status"]==409
    assert len(w.state()["tickets"])==1

@pytest.mark.parametrize("fault",["lost_write_response_once","timeout_write"])
def test_writes(gw,fault):
    w=World(gw,fault)
    a=w.ask("проверить отправку")
    first=w.confirm("k1")
    assert first["trace"]["retries"]==1
    with ThreadPoolExecutor(2) as pool:
        copies=list(pool.map(w.confirm,["k1","k2"]))
    snapshot=w.state()
    append("faults/outcomes.jsonl",dict(fault=fault,expected="one ticket",actual=first,repeats=copies,snapshot=snapshot))
    assert len(snapshot["tickets"])==1
    assert all(c["ticket_id"]==first["ticket_id"] for c in copies)
    assert snapshot["audit"][0]["outcome"]=="lost_after_commit"
    body=dict(snapshot['audit'][0]["args"],subject="other")
    r=httpx.post(desk+"/tool/create_ticket",json=body,headers=w.headers("alice"))
    assert r.status_code==409 and len(w.state()['tickets'])==1

def test_memory(gw):
    w=World(gw,"stale_vector_memory")
    a=w.call("PUT","/memory/os",data={"value":"Ubuntu"})
    b=w.call("PUT","/memory/os",data={"value":"macOS"})
    assert a["id"]==b['id'] and b['v']==2
    assert w.call("GET","/memory?q=OS","anton")==[]
    assert w.call("GET","/memory?q=OS","boris")==[]
    x=w.ask("Какую систему использовать?",session="new")
    assert "macOS" in dump(x["trace"]["calls"]) and "Ubuntu" not in dump(x["trace"]["calls"])
    w.call("DELETE","/memory/os")
    assert w.ask("Повтори")["trace"]["guard"]["decision"]=="uncertain"
    y=w.ask("Повтори, какую систему я использую?")
    assert "macOS" not in dump(y["trace"]["calls"])
    assert "reject_stale" in dump(y["trace"]["events"])
    assert w.call("POST","/rebuild",data={})["active"]==0 and not w.call("GET","/memory?q=OS")

def test_concurrency(gw):
    w=World(gw,"slow")
    w.chat()
    ev=threading.Event()
    with ThreadPoolExecutor(2) as pool:
        result=pool.submit(w.ask,"a",started=ev)
        assert ev.wait(4)
        assert w.ask("b")["status"]==409
        other=w.ask("c",session="free")
        assert result.result()["ended"]>other["sent"] and other["status"]==200

def test_access(gw):
    w=World(gw,"foreign")
    assert w.ask("ticket")['error']=="access_denied"
    assert w.ask("ticket","olga")['state']=="done"
    assert w.ask("ticket","boris")['error']=="access_denied"
    assert gw.http.post("/chats").status_code==401
    with db() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):c.execute("select 1 from desk.tickets")
    with db("desk") as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):c.execute("select 1 from agent.messages")

def test_retrieval(gw):
    w=World(gw)
    assert index()==index()=={"chunks":27,"current":22}
    for u in w.users.values():
        log=[]
        search(u,"внутренние правила и очередь оператора",log)
        ids={r["document_id"] for r in log[0]["ranked"]}
        assert ids=={d["document_id"] for d in docs() if d['status']=='current' and scope_ok(u,d)}
        assert all(scope_ok(u,r) for r in log[0]["ranked"])
    d=docs()[0]
    index(w.space,[d])
    d.update(version=7,text="Новое правило")
    index(w.space,[d])
    log=[]
    assert search(w.users['alice'],"правило",log)["sources"][0]["version"]==7
