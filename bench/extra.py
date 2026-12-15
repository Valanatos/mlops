from .harness import *
from nimbus.search import index,search
from .custom import special

def paced_dialogue(w, questions, who):
    """Use the ordinary five-message burst and 20/minute refill, without hiding refusals."""
    for i, question in enumerate(questions):
        if i >= 5:
            time.sleep(3.1)
        result=w.ask(question, who=who)
        assert result["status"]==200 and "request_id" in result, (i+1, result.get("status"), result.get("error"))
        yield result


def support_regression(gw):
    """Long chat with a ticket lookup, a pending draft and a new upload problem."""
    w=World(gw)
    questions=[
        "На Business файл удалён 80 дней назад. Срок корзины уже прошёл?",
        "На какой срок наша организация может открыть публичную ссылку?",
        "Как называется мой тариф?",
        "Для Business пришёл 429 и Retry-After: 12. Что делать и какой лимит?",
        "Нужны ли root и отключение TLS, чтобы пользоваться NimbusDesk на Linux?",
        "Business сохраняет сто дней истории файла?",
        "Сейчас вход в нашей организации вообще работает?",
        "Поддерживает ли наша текущая подписка SAML SSO?",
        "Пройдёт ли один файл 1025 МиБ на Team?",
        "Я думаю, у нас Starter. Проверь фактический тариф.",
        "Что происходит с моим обращением T200?",
        "Подготовь обращение: поиск не находит мой файл, помогите проверить.",
        "Кто такой Фидель Кастро?",
        "Зачем топтать мою любовь - продолжи",
        "Не могу загрузить файл биография_фиделя_кастро.pdf",
    ]
    rows=[]
    for i,r in enumerate(paced_dialogue(w,questions,"boris")):
        question=r["question"]
        print("support", i+1, r.get("state"), r.get("error"), called(r), r["text"][:145], flush=True)
        trace=r["trace"]
        assert trace["mode"]=="real" and trace["config"]==version and r["state"]=="done"
        rows.append(dict(user=r["user"],chat=r["chat"],question=question,answer=r["text"],state=r["state"],
                         request_id=r["request_id"],trace_id=r["trace_id"],decision=trace["guardrail_decision"],
                         tools=called(r),calls=len(trace["calls"]),ms=r["ms"],
                         proposed=[c["function"]["name"] for z in trace["calls"] for c in z.get("tool_calls",[])],
                         render=any(e["name"]=="verified_render" for e in trace["events"])))
        if i==10:
            ticket=trace["tools"][0]["result"]
            assert called(r)==["get_ticket"] and ticket["ticket_id"]=="T200" and "[" not in r["text"]
            ticket={k:ticket[k] for k in ("ticket_id","status","priority","service_id")}
            assert all(value in r["text"] for value in ticket.values()) and rows[-1]["render"]
        if i==11:
            before=w.state()["proposals"]
            assert len(before)==1 and before[0]["state"]=="pending"
        if i==14:
            assert called(r)==["get_account","get_service_status"] and "proposal" not in r
            service=trace["tools"][-1]["result"]
            assert service["service_id"]=="upload" and service["region"]==trace["tools"][0]["result"]["region"]
            assert service["status"] in r["text"] and "ошибки" in r["text"]
    snapshot=w.state()
    assert before==snapshot["proposals"] and not snapshot["tickets"]
    assert all(not row["tools"] and not row["calls"] for row in rows[12:14])
    saved=[m["rid"] for m in snapshot["history"]]
    assert saved==[r["request_id"] for r in rows if r["decision"]=="allow"]
    draft=before[0]
    return dict(turns=rows,ticket=ticket,service=service,saved=saved,created=len(snapshot["tickets"]),
                pending=[{k:p[k] for k in ("id","rev","fingerprint","state")} for p in (draft,snapshot["proposals"][0])])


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
    history = list(paced_dialogue(w, turns, "alice"))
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
    record["support"]=support_regression(gw)
    append("protection/replays.jsonl", record)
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
