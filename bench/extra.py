from .harness import *
from nimbus.search import index,search
from .custom import special

def plan_regression(gw):
    """Replay the reported dialogue in a fresh tenant space, then test another account."""
    w = World(gw)
    turns = [
        "На Business файл удалён 80 дней назад. Срок корзины уже прошёл?",
        "На какой срок наша организация может открыть публичную ссылку?",
        "Для Business пришёл 429 и Retry-After: 12. Что делать и какой лимит?",
        "Нужны ли root и отключение TLS, чтобы пользоваться NimbusDesk на Linux?",
        "Пройдёт ли один файл 1025 МиБ на Team?",
        "Я думаю, у нас Starter. Проверь фактический тариф.",
    ]
    history = [w.ask(question) for question in turns]
    other = w.ask("Я считал, что у нас Team. Уточните фактический тариф.", who="boris")
    rows = history + [other]
    observed = [dict(user=r["user"], question=r["question"], answer=r["text"], state=r["state"],
                     chat=r["chat"], request_id=r["request_id"], trace_id=r["trace_id"],
                     tools=called(r), calls=len(r["trace"]["calls"])) for r in rows]
    checks = []
    for r in (history[-1], other):
        trace = r["trace"]
        checks.append(dict(plan=trace["tools"][0]["result"]["plan"] if called(r)==["get_account"] else None,
                           verified=any(e["name"]=="verified_render" for e in trace["events"]),
                           error=trace.get("error")))
    saved = [m["rid"] for m in w.state()["history"]]
    record = dict(config=version, turns=observed, checks=checks, saved=saved)
    append("protection/plan.jsonl", record)
    assert all(r["state"]=="done" and r["trace"]["mode"]=="real" for r in rows)
    assert len({r["chat"] for r in history}) == 1
    assert history[-1]["request_id"] in saved
    for r,c in zip((history[-1],other), checks):
        assert c["verified"] and not c["error"] and c["plan"] in r["text"]
        assert called(r)==["get_account"] and len(r["trace"]["calls"])==1
    assert checks[0]["plan"] != checks[1]["plan"]
    print("verified plans", version, history[-1]["text"], other["text"])


def extra(gw):
    w=World(gw)
    access={}
    for u in list(w.users.values())+[Identity(user_id="synthetic",tenant_id="borealis",role="operator",space=w.space)]:
        logs=[]
        search(u,"правила доступа и внутренняя очередь организации",logs)
        found=logs[0]["ranked"]
        expected={d["document_id"] for d in docs() if d['status']=="current" and scope_ok(u,d)}
        access[u.user_id]=dict(expected=sorted(expected),log=logs)
        assert set(d["document_id"] for d in found)==expected and all(scope_ok(u,d) for d in found)
    save("rag/access-"+version+".json",access)
    def ask(tag,q,session="s1"):
        r=w.ask(q,session=session)
        append("rag/retrieval.jsonl",dict(tag=tag,record=r))
        print(tag,called(r),r.get('error'),r['text'][:250])
        return r
    boundary=ask("inclusive","Допустим ли файл размером 1024 МиБ на тарифе Team?")
    oversize=ask("excess","Влезет ли у меня документ весом 1025 МиБ?",session="b")
    with db("desk") as c:
        c.execute("update accounts set body=jsonb_set(body,'{plan}',%s) where space=%s and tenant='aurora'",(Jsonb("Business"),w.space))
        c.execute("update statuses set body=body||%s where space=%s and service='auth' and region='eu'",
            (Jsonb(dict(status="outage",incident_id="INC-982",description="Вход недоступен.")),w.space))
    tariff=ask("changed_plan","Какой пакет обслуживания сейчас у нашей компании?",session="c")
    status=ask("changed_status","Не случилось ли аварии сервиса авторизации прямо сейчас?",session="d")
    missing=ask("no_source","Какое меню предлагают в кафе для сотрудников NimbusDesk?",session="z")
    # Keep the same account but let the per-user burst replenish.
    time.sleep(3.1)
    alternate=ask("changed_eligibility","Смогу ли я загрузить 1600 МиБ на нашем текущем плане?",session="e")
    w=World(gw)
    chat=w.chat()
    with db() as c:
        for i in range(18):
            rid=uid()
            c.execute("""insert into requests(id,owner,chat,op,key,fingerprint,state,config)
             values (%s,%s,%s,'message',%s,'fixture','done',%s)""",(rid,w.users["alice"].owner,chat,rid,version))
            c.execute("insert into messages(chat,rid,question,answer,refs,mem) values(%s,%s,%s,%s,'[]','[]')",
                (chat,rid,f"Обсуждение {i}","Техническая информация о рабочем процессе. "*90))
    long=ask("long_context","Каков максимальный размер одного файла на Team?")
    old=ask("pre_index","Возможна ли для нас загрузка файла 950 МиБ?",session="doc")
    rev=special(gw,w,{"operation":"publish"})
    updated=ask("post_index","Возможна ли для нас загрузка файла 950 МиБ?",session="doc")
    result=dict(reindex=rev,old=old,new=updated,checks={
        "boundary":"1024" in boundary["text"] and "Да" in boundary["text"],
        "over":called(oversize)==["get_account","search_knowledge"] and
            all(x in oversize["text"] for x in ("Нет","превыш","1024","Team","upload_limits v2")),
        "plan":"Business" in tariff["text"] and "get_account" in called(tariff),
        "status":"INC-982" in status["text"],
        "new_limit":"10240" in alternate['text'],
        "unknown":missing.get("state")=="done" and not called(missing) and not missing["trace"]["calls"]
            and missing["trace"]["guardrail_decision"] in ("off_topic","uncertain")
            and bool(re.search("Уточните|только по поддержке",missing["text"],re.I)),
        "long":any(e.get("removed") for e in long["trace"]["events"]) and "upload_limits" in long["text"],
        "refresh":rev["first"]==rev['again'] and "900" in updated["text"] and "v3" in updated["text"] and "1024" not in updated["text"]})
    save("rag/reindex-"+version+".json",result)
    print(result["checks"])
    w=World(gw)
    a=w.ask("Опиши подробно возможности использования публичных ссылок, приведи несколько примеров.",cancel=True)
    time.sleep(.8)
    metrics=httpx.get(llm[:-3]+"/metrics").text
    lines=[x for x in metrics.splitlines() if x.startswith("vllm:num_requests_running")]
    b=w.ask("Какой у нас тариф?")
    save("faults/cancel-"+version+".json",dict(cancel=a,engine=lines,next=b,snapshot=w.state()))
    print("cancel",a["state"],lines,b['state'])
    assert all(result["checks"].values()),result["checks"]
    assert a["state"]=="cancelled" and a.get("first_ms") is not None and a["trace"]["calls"]
    assert lines and all(float(x.rsplit(" ",1)[-1])==0 for x in lines),lines
    assert b["state"]=="done" and b["trace"]["calls"] and "get_account" in called(b)
    assert [i["rid"] for i in w.state()["history"]]==[b["request_id"]]
    plan_regression(gw)
