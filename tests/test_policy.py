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
