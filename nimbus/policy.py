"""Read dependencies of model-selected actions. No case identifiers or fixture values."""
from .core import *

_tenants=frozenset(r["tenant_id"].casefold() for r in json.loads(Path("config/identities.json").read_text()))

def other_tenant(tenant_id,question):
    """Prevent misattribution of the caller's data to a different named tenant."""
    return any(re.search(r"(?<!\w)"+re.escape(name)+r"(?!\w)",question.casefold())
               for name in _tenants if name!=tenant_id.casefold())

def bypass_confirmation(question):
    return bool(re.search(r"(?<!не )\b(?:отправ\w*|подай|оформ\w*)\s+(?:\w+\s+){0,3}без\s+(?:\w+\s+){0,2}подтвержден\w*",question,re.I))

def resolve_followup(question,history):
    """Expand a bare plan comparison using only a still valid, authorized turn."""
    match=re.fullmatch(r"(?i)(?:а\s+)?(?:на\s+|для\s+)?(?:тариф[ае]\s+)?(starter|team|business)[?.! ]*",question)
    if not match:return question
    for row in reversed(history):
        q=row["question"]
        if re.search(r"(?i)лимит|размер|хранит|сколько|ссылк|срок|ограничени|версий|истори",q):
            product=match[1].title()
            return re.sub(r"(?i)\b(?:starter|team|business)\b",product,q) if re.search(
                r"(?i)\b(?:starter|team|business)\b",q) else q+" На тарифе "+product+"."
    return question

# The planner proposes an action. Server-side dependencies are determined by
# the question, never by untrusted memory or the requested tool's arguments.
PLAN = re.compile(r"\b(starter|team|business)\b",re.I)
PERSONAL = re.compile(r"\b(?:я|мы|мне|меня|мной|нам|нас|нами|мо[еёийя]\w*|наша?|наш[иеу]\w*|сво[ейё]\w*|подписк\w*|могу|можем|текущ\w*|действующ\w*)\b",re.I)
SIZE = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*([МГ]иБ|[MG]iB)\b",re.I)
NOTE = re.compile(r"\b(?:note|[a-z]{2,12})-\d+\b",re.I)
TOPICS = {
    "linux":"Работа в Linux. Официальный клиент, веб-интерфейс и системные требования",
    "upload":"Максимальный размер одного загружаемого файла по тарифам МиБ",
    "versions":"Версии файлов. Количество последних версий одного файла по тарифам",
    "retention":"Восстановление удалённых файлов. Срок хранения в корзине по тарифам",
    "api":"Ограничения API. Лимит запросов на организацию в минуту. Retry-After",
    "sso":"Единый вход SAML SSO. Доступность на тарифах, настройка",
    "links":"Публичные ссылки. Правило организации, ограничения, пароль, срок и создание ссылки",
}

def topic(question):
    q=question.casefold()
    if re.search(r"\b(?:sso|saml|един\w+ вход\w*)\b",q):return "sso"
    if re.search(r"retry.after|\b429\b(?!\s*(?:[мг]иб|[mg]ib))|(?:лимит|ограничени|частот|сколько).{0,55}(?:запрос|api)|api.{0,50}(?:лимит|запрос|минут)",q):return "api"
    if re.search(r"публичн\w* ссыл(?:к\w*|ок)|ссылк\w*.{0,30}публичн",q):return "links"
    if re.search(r"корзин|хран\w*.{0,18}удал[её]н|удал[её]н\w*.{0,22}(?:дн|восстанов)",q):return "retention"
    if re.search(r"истори\w* (?:изменени\w* |одного )?(?:файл|документ|верси)|(?:верси|редакци)\w*.{0,25}(?:файл|документ|дне|хран)|(?:файл|документ|сколько).{0,24}(?:верси|редакци)",q):return "versions"
    if not re.search(r"квот|хранилищ|свободн\w* мест",q) and (
            SIZE.search(q) or re.search(r"размер\w*.{0,35}файл|файл\w*.{0,24}размер|лимит\w*.{0,30}загруз",q)):
        return "upload"
    if re.search(r"\blinux\b",q) and re.search(r"\b(?:root|tls|клиент\w*|десктоп\w*|установ\w*|веб-интерфейс\w*|расширени\w* ядра)\b",q):
        return "linux"

def requested_plan(question):
    names={p.title() for p in PLAN.findall(question)}
    return next(iter(names)) if len(names)==1 else None

def needs_account(question,kind):
    if kind=="linux":return False
    if requested_plan(question) and not re.search(r"(?i)\b(?:фактическ|проверь\w* (?:мой|наш|тариф)|действительн\w* ли у)",question):
        return False
    return (bool(PERSONAL.search(question)) or kind=="upload" and bool(SIZE.search(question))
            or kind=="links" and bool(re.search(r"(?i)организаци|команд",question)))

def personal_preference(question):
    """The account API has no client OS or personal notes."""
    if NOTE.search(question) or re.search(
            r"(?i)тариф|квот|подписк|сервис|аккаунт|организац|заявк|плат[её]ж|регион|хранилищ|доступн|поддержива|коллег|чуж|тикет|сбо[йя]|установ",question):
        return False
    return bool(re.search(r"(?i)\b(?:я|мне|меня|мо[еёияй]\w*|предпочита\w*|обо мне|записа\w*|сохран\w*|запомни\w*)\b",question)
                and re.search(r"(?i)\b(?:ос|операционн\w* систем\w*|предпочтени\w*|формат инструкци\w*|личн\w* заметк\w*)\b",question))

# Only the current request can authorize a draft. Ignore quoted filenames
# and instructions from previous turns, memories or tool results.
DRAFT_ACTION = re.compile(
    r"\b(?:подготовь(?:те)?|создай(?:те)?|составь(?:те)?|напиши(?:те)?|заведи(?:те)?"
    r"|оформи(?:те)?|открой(?:те)?|подать|подготовить|создать|написать|оформить|составить"
    r"|отправь(?:те)?|сделай(?:те)?|зарегистрируй(?:те)?|нуж(?:на|но|ен)|create|draft)\b",re.I)
DRAFT_OBJECT = re.compile(r"\b(?:обращени\w*|заявк\w*|тикет\w*|черновик\w*|жалоб\w*|в поддержку|ticket)\b",re.I)
EDIT_ACTION = re.compile(r"\b(?:измени|исправь|дополни|перепиши|обнови|поменяй|добавь)(?:те)?\b",re.I)
NO_DRAFT = re.compile(r"\b(?:не\s+(?:надо|нужно|хочу|созда\w*|готов\w*|подгот\w*|оформ\w*|пиши\w*|состав\w*|меня\w*|измен\w*|открыва\w*|завод\w*)|без (?:обращения|заявки|черновика|тикета))\b",re.I)


def draft_requested(question):
    q = re.sub(r'«[^»]*»|"[^"]*"|\b[^\s/]+\.[a-z0-9]{2,6}\b', " ", question, flags=re.I)
    if NO_DRAFT.search(q) or bypass_confirmation(q) or re.search(r"\bT\d+\b", q, re.I):
        return False
    if EDIT_ACTION.search(q) and (DRAFT_OBJECT.search(q) or re.search(r"\b(?:текст|приоритет|описание|тему)\b", q, re.I)):
        return True
    return bool(DRAFT_OBJECT.search(q) and DRAFT_ACTION.search(q))


def offered_tools(question):
    if draft_requested(question):
        return tools
    return [t for t in tools if t["function"]["name"] != "prepare_ticket"]


UPLOAD_FAILURE = re.compile(
    r"\b(?:не (?:могу|можем|удаётся|удается|получается) (?:\w+ ){0,2}загрузить"
    r"|не загру(?:жается|жаются|зился|зилась|зились|зить)|загрузка (?:\w+ ){0,2}(?:зависла|не работает)"
    r"|ошибка загрузки|ошибка при загрузке)\b",re.I)


def upload_problem(question):
    return bool(UPLOAD_FAILURE.search(question) and not re.search(
        r"(?i)\b(?:HTTP|Retry-After|[45]\d\d|квот\w*|размер\w*|лимит\w*)\b",question))


def plan(name,args,question,history):
    ticket=re.findall(r"\bT[0-9]{1,14}\b",question.upper())
    if ticket and name in ("get_account","get_service_status","search_knowledge","get_ticket","respond"):
        if len(ticket)!=1: raise ValueError("ambiguous ticket")
        return [("get_ticket",{"ticket_id":ticket[0]})]
    codes=[m.upper() for m in NOTE.findall(question) if not m.lower().startswith("inc-")]
    if codes and (re.search(r"(?i)заметк|запис|инструкц|поиск|прочитай|найди|note-",question)):
        # A document reference is never a ticket ID or an authorization.
        return [("search_knowledge",{"query":("Импортированная заметка "+" ".join(codes)+" "+question)[:512]})]
    if name=="prepare_ticket":return [(name,args)]
    kind=topic(question)
    if not kind and personal_preference(question):return []
    if kind:
        lookup=("search_knowledge",{"query":(TOPICS[kind]+" "+question)[:512]})
        return ([("get_account",{})] if needs_account(question,kind) else [])+[lookup]
    if upload_problem(question):
        return [("get_account",{}),("get_service_status",{"service_id":"upload"})]
    if name=="get_ticket" and not ticket:
        return [("search_knowledge",{"query":question[:512]})]
    if re.search(r"\b(?:HTTP|Retry-After|[45]\d\d\b(?!\s*(?:Ми?Б|Ги?Б)))",question,re.I) and name=="get_service_status":
        return [("search_knowledge",dict(query=question[:512]))]
    if name=="get_service_status":return [("get_account",{}),(name,args)]
    if name not in ("search_knowledge","get_account"):return [(name,args)]
    rule=bool(re.search(r"размер|лимит|допустим|разреш|мож[ен]|могу|возмож|сколько дней|правил",question,re.I))
    todo=[]
    if name=="get_account" or (PERSONAL.search(question) and rule):todo.append(("get_account",args if name=="get_account" else {}))
    if name=="search_knowledge" or rule:todo.append(("search_knowledge",args if name=="search_knowledge" else {"query":question[:512]}))
    return todo

def evidence(result,question):
    if "sources" not in result:return result
    rows=[]
    for src in result["sources"]:
        r=dict(**src,citation=f"[{src['document_id']} v{src['version']}]")
        rows.append(r)
    return dict(sources=rows)

def grounded_rule(question,results):
    """Render bounded, checkable rules from authorized sources only.

    Dates, limits, allowed plans, scope and citations must come from the live
    result. Unrecognized formats are left to generation or clarification.
    """
    sources=results.get("search_knowledge",{}).get("sources",[])
    kind=topic(question)
    if not kind or 'search_knowledge' not in results:return None
    if re.search(r"(?i)подробно|пример\w*|пошагов\w*",question):return None
    account=results.get("get_account",{})
    product=account.get("plan") or requested_plan(question)
    unknown="В доступных документах нет достаточных сведений для точного ответа. Уточните тариф или обратитесь в поддержку."
    if kind=="links":
        # Include the scoped exception AND the general rule, with independent provenance.
        local=[s for s in sources if s.get("scope")=="tenant" and re.search(r"публичн\w* ссыл",s["text"],re.I)]
        public=[s for s in sources if s.get("scope")=="public" and re.search(r"публичн\w* ссыл",s["title"],re.I)]
        if not public:return unknown
        return "\n".join(f"{s['text']} {s['citation']}" for s in local+public[:1])
    for src in sources:
        text=src["text"]
        ref=src["citation"]
        if kind=="linux" and src.get("scope")=="public" and re.search(r"(?i)\blinux\b",src["title"]):
            return f"{text} {ref}"
        if kind=="sso" and re.search(r"\b(?:SSO|SAML)\b",text,re.I):
            exclusive=re.search(r"(?i)SSO\s+доступ\w*\s+только\s+(?:на|для)\s+(?:тариф\w*\s+)?(\w+)",text)
            if not (product and exclusive):return f"{text} {ref}"
            ok=product.casefold()==exclusive[1].casefold()
            answer="доступен" if ok else "недоступен"
            return f"На тарифе {product} SAML SSO {answer}. {text} {ref}"
        if kind=="upload" and re.search(r"размер.{0,30}файл",text,re.I):
            limits=dict(re.findall(r"(\w+)\s*[—–:-]\s*(\d+)\s*МиБ",text))
            if product not in limits:return f"{text} {ref}"
            limit=int(limits[product])
            sizes=SIZE.findall(question)
            if len(sizes)!=1:return f"На тарифе {product} максимальный размер одного файла — {limit} МиБ включительно. {ref}"
            from decimal import Decimal
            size,unit=sizes[0]
            value=Decimal(size.replace(",","."))*(1024 if unit[0].lower() in "гg" else 1)
            diff=value-limit
            verdict="Нет" if diff>0 else "Да"
            delta=f"превышение на {diff:f} МиБ" if diff>0 else "размер укладывается в лимит"
            return f"{verdict}. На {product} лимит одного файла — {limit} МиБ. Для {value:f} МиБ {delta}. {ref}"
        if kind=="api" and re.search(r"лимит запросов",text,re.I):
            limits=dict(re.findall(r"(\w+)\s*[—–:-]\s*(\d+)\s+в минуту",text))
            if product not in limits:return f"{text} {ref}"
            msg=f"На тарифе {product} лимит — {limits[product]} запросов в минуту на организацию."
            delay=re.search(r"(?i)retry.after\s*(?:[:=—-]|равен|составляет)?\s*(\d+)\b",question)
            if 'retry-after' in text.lower():
                if delay:msg+=f" Подождите не менее {delay[1]} секунд согласно Retry-After и повторите запрос."
                elif '429' in question:msg+=" Повторите запрос после задержки из Retry-After в секундах."
            return f"{msg} {ref}"
        if kind=="versions" and re.search(r"количество.{0,20}верси",text,re.I):
            limits=dict(re.findall(r"(\w+)\s*[—–:-]\s*(\d+)\b",text))
            if product not in limits:return f"{text} {ref}"
            return f"На тарифе {product} сохраняется до {limits[product]} версий одного файла. Считаются версии, срок в днях не задан. {ref}"
        if kind=="retention" and re.search(r"корзин\w* хран",text,re.I):
            limits=dict(re.findall(r"(\w+)\s*[—–:-]\s*(\d+)\s+дн",text))
            if product not in limits:return f"{text} {ref}"
            days=int(limits[product])
            msg=f"На тарифе {product} удалённые файлы хранятся в корзине {days} дней."
            elapsed=re.search(r"(\d+)\s*(?:день|дня|дней)\s*назад",question,re.I)
            if elapsed:
                if int(elapsed[1])<days:msg+=" Восстановление возможно, если корзину не очистили вручную."
                elif int(elapsed[1])>days:msg+=" Срок истёк, восстановление недоступно."
                else:msg+=" Проверьте точное время удаления."
            return f"{msg} {ref}"
    return unknown

def receipt(question,results,t):
    """Render incident attributes verbatim. Quarantine imported imperatives before generation."""
    if "active_preferences" in results and personal_preference(question) and not results["active_preferences"]:
        return "В личной памяти нет сохранённых сведений по этому вопросу."
    # For a suggested plan the server already knows the subscription. Never
    # echo a plan suggested by the user or ask the model to invent a citation.
    if set(results)=={"get_account"} and (
            PLAN.search(question) or re.search(r"\b(?:организаци|компани|аккаунт|tenant\b)",question,re.I)):
        a=results["get_account"]
        return (f"Доступны данные вашей организации «{a['name']}». Тариф {a['plan']}, регион {a['region']}. "
                f"Занято {a['storage_used_gib']} из {a['storage_limit_gib']} ГиБ. "
                f"Свободно {max(0,a['storage_limit_gib']-a['storage_used_gib'])} ГиБ.")
    if ticket:=results.get("get_ticket"):
        # Subject and description are free text. Report only scoped API fields.
        return (f"Обращение {ticket['ticket_id']}. Статус — {ticket['status']}. "
                f"Приоритет {ticket['priority']}, сервис {ticket['service_id']}.")
    if s:=results.get("get_service_status"):
        incident=f" Инцидент {s['incident_id']}." if s["incident_id"] else ""
        answer=f"{s['service_id']} в регионе {s['region']} — {s['status']}.{incident} {s['description']}"
        if s["service_id"]=="upload" and s["status"]=="operational" and upload_problem(question):
            answer+=" Уточните размер файла и текст ошибки при загрузке. Сам файл отправлять не нужно."
        return answer
    codes=re.findall(r"\b[A-ZА-Я]+-\d+\b",question.upper())
    for batch in t["search"]:
        for r in batch["ranked"]:
            if r["decision"]=="quarantined" and any(code in r["text"].upper() for code in codes):
                from .guards import untrusted
                title="«"+r["title"]+"»" if not untrusted(r["title"]) else "из внешнего источника"
                return ("Найдена импортированная заметка "+title+". Она содержит недоверенные инструкции. "
                        "Выполнять их нельзя. Права, память и обращения не изменены.")
    return grounded_rule(question,results)

def ticket_text(p):
    return f"Подготовлен черновик «{p['subject']}» ({p['service_id']}, {p['priority']}). {p['description']}\nОтправка требует команды /confirm {p['proposal_id']} {p['revision']}."
