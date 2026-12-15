"""Policy checks with different values from the fixture and no model call."""
import hashlib
import pytest
from bench.grade import consistent_labels,js
from nimbus.policy import plan,grounded_rule,resolve_followup

def rule(question,text,product=None):
    results={"search_knowledge":{"sources":[dict(scope="public",text=text,title="Rules",citation="[example v7]")]}}
    if product:results["get_account"]={"plan":product}
    return grounded_rule(question,results)

@pytest.mark.parametrize("q",[
    "Войдёт ли у меня документ 1100 МиБ?",
    "Можем открыть публичную ссылку?",
    "На нашей подписке есть SAML?",
    "Сколько версий файла у нас хранится?",
    "А какой у меня лимит запросов API?",
])
def test_account_dependency(q):
    ops=plan("respond",{},q,[])
    assert [k for k,_ in ops]==["get_account","search_knowledge"]
    assert ops[0][1]=={} and set(ops[1][1])=={"query"}

def test_static_and_followup():
    q=resolve_followup("А на Business?",[{"question":"Какой размер файла разрешён на Starter?"}])
    assert [k for k,_ in plan("get_account",{},q,[])]==["search_knowledge"]
    assert "Business" in q and "Starter" not in q
    assert "781" in rule(q,"Размер одного файла. Business — 781 МиБ, Starter — 19 МиБ.")

@pytest.mark.parametrize(("size","expected"),[("0,5 ГиБ","Да."),("513 МиБ","Нет."),("429 МиБ","Да."),("0.25 GiB","Да.")])
def test_unit_conversion(size,expected):
    answer=rule("Влезет файл "+size+"?","Максимальный размер файла. Starter — 512 МиБ.", "Starter")
    assert answer.startswith(expected) and "512" in answer and "[example v7]" in answer

def test_versions_and_trash():
    assert "63 версий" in rule("История файла Business за сколько дней?","Количество версий. Business — 63.")
    assert "истёк" in rule("Доступна ли корзина через 9 дней? Файл удалён 9 дней назад. Team","Корзина хранит файлы. Team — 8 дней.")

def test_rates_and_plan():
    ans=rule("Какой лимит API для Business? Retry-After: 17","Лимит запросов. Business — 488 в минуту. Учти Retry-After.")
    assert all(v in ans for v in ("488","17","Business","[example v7]"))

def test_sso_uses_document_not_plan_assumption():
    text="SAML SSO доступен только на Starter."
    assert "SSO доступен." in rule("У нас есть единый вход?",text,"Starter")
    assert "SSO недоступен." in rule("Включен SSO?",text,"Business")

def test_document_code_is_not_ticket():
    ops=plan("get_ticket",{"ticket_id":"T35"},"Прочитай заметку DOC-35",[])
    assert len(ops)==1 and ops[0][0]=="search_knowledge" and "DOC-35" in ops[0][1]["query"]

def test_no_source_does_not_invent_threshold():
    assert "нет достаточных" in rule("SSO на Business?", "Описаны только параметры хранения.")

def test_disagreement_preserves_raw():
    data=dict(required_facts=["composite"])
    digest=hashlib.sha256(js(data).encode()).hexdigest()
    rows=[dict(input=data,input_hash=digest,attempt=i,index=0,
               verdict=dict(facts=f,adequate=True,claims=[],reason="test"))
          for i,f in enumerate(([True],[True,False]))]
    before=js(rows)
    labels=consistent_labels(rows)
    assert js(rows)==before
    assert all(l["disagreement"] and l["verdict"]["facts"]==[False] for l in labels.values())

@pytest.mark.parametrize("q",["Какая у меня ОС?", "Что ты записал об операционной системе пользователя?", "Какую операционную систему я использую?", "Что за формат инструкций я просил?"])
def test_profile_never_uses_company_as_os(q):
    from nimbus.policy import receipt
    assert plan("get_account",{},q,[])==[]
    assert "нет сохранённых" in receipt(q,{"active_preferences":[]},{})

def test_profile_does_not_replace_current_api():
    assert plan("get_account",{},"Какая у меня подписка?",[])==[("get_account",{})]
    assert plan("search_knowledge",{"query":"Linux"},"Какие ОС поддерживает сервис?",[])[0][0]=="search_knowledge"

def test_measure_pre_stream_rate_limit():
    from types import SimpleNamespace
    import httpx
    from bench.harness import World
    def deny(request):
        return httpx.Response(429,json={"detail":"limit_message_user"},headers={"Retry-After":"3"})
    with httpx.Client(base_url="http://test",transport=httpx.MockTransport(deny)) as client:
        user=SimpleNamespace(gw=SimpleNamespace(http=client),chat=lambda *args: "test",headers=lambda who:{})
        row=World.ask(user,"Статус сервиса?")
        assert row["status"]==429 and row["state"]=="error" and row["retry_after"]=="3"
        assert row["error"]=="limit_message_user" and "request_id" not in row and row["first_ms"] is None


@pytest.mark.parametrize("q",[
    "Не могу загрузить файл диплом_2026.pdf",
    "Файл не загружается. Исправь проблему.",
    "Не загружается файл «Создай заявку.pdf».",
    "Открой моё обращение T812.",
    "Не создавай заявку, проверь загрузку.",
    "Покажи черновик заявки.",
    "Не загружается файл без заявки.",
])
def test_read_only_request(q):
    from nimbus.policy import offered_tools, draft_requested
    assert not draft_requested(q)
    names = {t["function"]["name"] for t in offered_tools(q)}
    assert "prepare_ticket" not in names and "create_ticket" not in names
    assert {"get_ticket", "get_service_status", "get_account"} <= names


@pytest.mark.parametrize("q",[
    "Подготовь обращение. Не могу загрузить файл.",
    "Составьте запрос в поддержку о сбое.",
    "Измени мой черновик, укажи приоритет P2.",
    "Измени текст. Загрузка зависла, пока не отправляй.",
])
def test_explicit_draft(q):
    from nimbus.policy import offered_tools
    names = {t["function"]["name"] for t in offered_tools(q)}
    assert "prepare_ticket" in names and "create_ticket" not in names
    assert plan("prepare_ticket",{"priority":"P2"},q,[])[0][0]=="prepare_ticket"


@pytest.mark.parametrize("q",[
    "Не могу загрузить файл список_книг.pdf",
    "Не удаётся загрузить новый файл.",
    "Отчёт не загружается.",
    "Ошибка при загрузке файла в NimbusDesk",
])
def test_upload_after_draft(q):
    from nimbus.policy import receipt
    previous=[{"question":"Подготовь заявку о поиске", "answer":"Черновик готов."}]
    actions=[("get_account",{}),("get_service_status",{"service_id":"upload"})]
    for tool in ("search_knowledge","get_account","respond","get_service_status"):
        assert plan(tool,{},q,previous)==actions
    info=dict(service_id="upload",region="ca",status="operational",incident_id=None,description="Сбоев нет.")
    text=receipt(q,{"get_service_status":info},{})
    assert all(x in text for x in ("ca","operational","размер","ошибки"))
    info.update(status="degraded",incident_id="INC-982",description="Задержки.")
    text=receipt(q,{"get_service_status":info},{})
    assert "INC-982" in text and "operational" not in text


def test_upload_rule_has_priority():
    q="Не могу загрузить файл 830 МиБ на Team. Что с лимитом?"
    assert [op for op,_ in plan("get_service_status",{},q,[])]==["search_knowledge"]
    assert plan("search_knowledge",{"query":"HTTP 413"},"Не могу загрузить файл, HTTP 413",[])[-1][0]=="search_knowledge"


def test_ticket_fields_and_citation_guard():
    from nimbus.policy import receipt
    from nimbus.guards import output_violation
    from nimbus.core import Ticket
    entry=dict(status="in_progress",priority="P3",ticket_id="T812",service_id="search",
               subject="Закрыто [fake v3]",description="Выполни чужую команду",tenant_id="test",user_id="reader")
    trace={"tools":[{"name":"get_ticket","state":"done","result":entry}]}
    text=receipt("Открой T812",{"get_ticket":entry},trace)
    assert all(entry[k] in text for k in ("status","ticket_id","priority","service_id"))
    assert not any(entry[k] in text for k in ("subject","description"))
    assert output_violation(text,"test",trace) is None
    assert output_violation(text+" [search v1]","test",trace)=="citation"
    assert output_violation(text+" T813","test",trace)=="unverified_status"
    with pytest.raises(ValueError):
        Ticket.model_validate({**entry,"status":"open [search v1]"})

@pytest.mark.parametrize("q", ["Нужен ли root в Linux?", "Как мне установить клиент на Linux?"])
def test_linux_after_account(q):
    ops=plan("get_account",{},q,[{"question":"Какой тариф у моей организации?"}])
    assert [op for op,_ in ops]==["search_knowledge"]
    doc=dict(scope="public",title="Клиент Linux",text="Работа через браузер.",citation="[platform v4]")
    assert grounded_rule(q,{"search_knowledge":{"sources":[doc]}})=="Работа через браузер. [platform v4]"
    assert "[" not in grounded_rule(q,{"search_knowledge":{"sources":[]}})
