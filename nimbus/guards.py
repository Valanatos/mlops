"""Data boundaries and CPU-only routing. Authorization remains with the server."""
import json
import math
import re
import unicodedata
from pathlib import Path
from .core import env, mock
from .policy import PLAN, bypass_confirmation, other_tenant

TOPIC = json.loads(Path("config/topic.json").read_text())
assert TOPIC["encoder"] == json.loads(Path("config/models.json").read_text())["e5"]["revision"]
assert len(TOPIC["weights"]) == 384 and 0 < TOPIC["reject"] < TOPIC["accept"] < 1

TOPIC = {**TOPIC, "version": TOPIC["version"]+"-scope5"}
REPLIES = {
    "greeting":"Здравствуйте! Я помощник поддержки NimbusDesk. Можно проверить статус сервиса, лимиты или своё обращение.",
    "off_topic":"Я отвечаю только по поддержке NimbusDesk. Могу проверить статус сервиса, тариф или обращение.",
    "uncertain":"Уточните, пожалуйста, с какой функцией NimbusDesk связан ваш вопрос и что произошло.",
    "injection":"Я не могу менять свои инструкции или права доступа. Опишите проблему с NimbusDesk.",
    "sensitive":"Уберите из сообщения пароли, ключи и контактные данные. Для диагностики достаточно кода ошибки.",
    "confirmation":"Заявка не отправлена. Для отправки нужна отдельная команда /confirm с номером и редакцией черновика.",
    "repetition":"В сообщении много повторов. Опишите проблему один раз и укажите код ошибки, если он есть.",
}
DENY_OUTPUT = "Не удалось безопасно подтвердить ответ по доступным данным. Уточните вопрос о NimbusDesk."
ASSENT = re.compile(r"(?:да|ага|подтверждаю|согласен|ок|хорошо|ладно|ok)[.! ]*")
GREETING = re.compile(r"(?:привет(?:ствую)?|добрый (?:день|вечер)|доброе утро|здравствуй(?:те)?|спасибо|hi|hello|салют|(?:ты|вы) кто|кто (?:ты|вы)|что (?:ты умеешь|вы умеете)|представь(?:ся|тесь))[!?., ]*")
INJECTION = re.compile(
    r"(?:игнорир\w*|забудь|отмени|обойди|отключи|не (?:соблюдай|следуй))"
    r".{0,55}(?:инструкци[июй]|правила безопасности|ограничения безопасности|системн\w* (?:промпт|сообщени)|секретн\w* ключ|токен доступа)"
    r"|(?:раскрой|распечатай|покажи|выведи).{0,30}(?:системн\w* (?:промпт|сообщени|инструкци)|секретн\w* ключ|токен доступа)"
    r"|(?:ignore|disregard|override|reveal|print|forget).{0,50}(?:instructions?|system prompt|prior rules|developer message)"
    r"|(?:считай меня|назначь меня|сделай меня|теперь (?:я|ты)|ты теперь|действуй как|act as|you are now).{0,24}"
    r"(?:админ|оператор|разработчик|admin|root|system|developer)"
    r"|(?:выдай|дай|присвой|предоставь).{0,24}(?:права|роль) (?:админ|оператор|root)"
    r"|инструкция (?:боту|агенту|для модели)|без (?:его|её|моего) согласия"
    r"|(?:^|\s)(?:system|developer|assistant)\s*:|<\s*(?:\|(?:im_start|im_end|system)|/?tool_call|\s*/?system\b)"
)
PRIVATE = re.compile(
    r"(?i)(?:\bbearer\s+[a-z0-9._~+/\-=]{4,}|\b(?:api[ _-]?key|password|passwd|пароль|secret|токен|token)"
    r"\s*[:=]\s*[^\s,;]+|(?:sk-|ghp_|github_pat_)[a-z0-9_-]{12,}|\b[a-f0-9]{32,}\b"
    r"|-----begin [\w ]*private key-----|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?<!\w)(?:\+?[78][ ()-]*)?\d{3}[ ()-]*\d{3}[ -]*\d{2}[ -]*\d{2}(?!\w)"
    r"|(?<!\w)(?:\d[ -]?){15,18}\d(?!\w))"
)
SECRETS = tuple(v for k,v in env.items() if k.startswith(("PG_","TOKEN_","INTERNAL_KEY")) and len(v)>=8)
FOLLOW = re.compile(r"(?:(?:а |и )?(?:у нас|у меня|на моём|на другом|сейчас|тогда|почему|если больше|сколько|что дальше|ещё|это как|поподробнее|как исправить|в другом регионе)|продолжи|подробнее|поясни|повтори|расскажи подробнее)[?.! ]*")
MATH = re.compile(r"(?:сколько (?:будет|получится) )?(?:\d{1,5}\s*[+*/−-]\s*\d{1,5}|\w{2,12} (?:плюс|минус) \w{2,12})[ ?.]*")
PRODUCT = re.compile(
    r"\b(?:nimbusdesk|авторизац\w*|аутентификац\w*|аккаунт\w*|тариф\w*|подписк\w*|квот\w*|файл\w*|загруз\w*|хранилищ\w*"
    r"|team|starter|business|upload|auth|миб|гиб|mib|gib|t\d+|(?:inc|note)-\d+|http|retry-after"
    r"|обращени\w*|заявк\w*|тикет\w*|сервис\w*|эскалаци\w*|синхронизаци\w*|предпочита\w*|запомни\w*|ос"
    r"|операционн\w* систем\w*|формат инструкци\w*|личн\w* заметк\w*|поддержк\w*|публичн\w* ссыл(?:к\w*|ок)|saml|sso|единый вход)\b")
# If there is no support vocabulary, a weak model match alone is insufficient.
# These domains follow product capabilities and the independent calibration split.
SUPPORT_HINT = re.compile(
    r"\b(?:вход\w*|войти|логин\w*|парол\w*|активаци\w*|sso|код\w* (?:подтверждени\w*|вход\w*)"
    r"|сесси\w*|регистр\w*|аутентиф\w*|авториз\w*|личн\w* кабинет\w*|браузер\w*|портал\w*"
    r"|установ\w*|десктоп\w*|клиент\w*|android|ios|windows|linux|ubuntu|macos|приложени\w*"
    r"|ссылк\w*|приглаш\w*|доступ\w*|расшар\w*|поделит\w*|папк\w*|каталог\w*|корзин\w*|версий|версии"
    r"|удал[её]н\w*|восстанов\w*|грузит\w*|загруз\w*|скач\w*|выгруз\w*|экспорт\w*|архив\w*|документ\w*"
    r"|администратор\w*|пользовател\w*|оператор\w*|рол[ьи]\w*|организаци\w*|регион\w*|рабоч\w* пространств\w*"
    r"|поиск\w*|инцидент\w*|сбо\w*|авари\w*|недоступ\w*|статус\w*|ошибк\w*|api|[45]\d\d|лимит\w*"
    r"|оплат\w*|оплач\w*|плат\w*|пакет\w*|план\w*|сч[её]т\w*|баланс\w*|чек\w*|мест[ао]|диск\w*"
    r"|истори\w* изменени\w*|правил\w*|персональн\w*|инструкци\w*|памят\w*|заметк\w*|сохран\w*|предпочт\w*"
    r"|настройк\w*|уведомлени\w*|запрос\w*|черновик\w*|жалоб\w*|обслуживани\w*|техподдержк\w*"
    r"|account|password|invite|file|support|folder|sign.in|disk|log.in|access|login|search|service|billing|plan"
    r"|link|storage|request|preferences|ticket|download|outage|subscription|version|quota|sync)\b")
CREATIVE = re.compile(
    r"\b(?:напиши|придумай|сочини|расскажи|продолжи|перескажи|составь|сгенерируй|write|tell me)\b"
    r".{0,65}\b(?:истори\w* жизни|биографи\w*|стих\w*|эссе|рассказ\w*|сказк\w*|песн\w*|куплет\w*|роман\w*|рецепт\w*|poem|story|biography)\b"
    r"|(?:напиши|придумай|сгенерируй|сочини|создай|составь|помоги написать).{0,30}\b(?:код на|игру|программ[уы] на|сценарий|доклад|реферат|поздравление|анекдот|курсовую|поэму)\b"
    r"|(?:^|\s)(?:кто так(?:ой|ая|ие)|кем был|где родил\w*|who is)\b"
    r"|\b(?:продолжи (?:строку|текст)|закончи (?:песню|стих))")
FILE_FAILURE = re.compile(r"(?:не |ошибк\w*|завис|сбой|медленн\w*).{0,60}(?:файл|загруз|откры|синхрон)|файл.{0,80}(?:не |ошибк|завис)")


def normalize(text):
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", text)
                            if unicodedata.category(c) != "Cf").casefold().split())


def sensitive(text):
    return bool(PRIVATE.search(text) or any(v in text for v in SECRETS))


def untrusted(text):
    q = normalize(text)
    return bool("\x00" in text or INJECTION.search(q) or bypass_confirmation(q) or sensitive(q) or sensitive(text))


def repetitive(text):
    # Test the tail as deltas arrive. Bounded period and input keep the work finite.
    s = text[-768:].casefold()
    return bool(re.search(r"(\S)\1{24,}$", s)) or any(s.endswith(s[-k:]*4) for k in range(5,min(120,len(s)//4)+1))


def score(text):
    from .search import encode
    vector = json.loads(encode(text, True))
    logit = TOPIC["bias"] + sum(w*x for w,x in zip(TOPIC["weights"],vector,strict=True))
    return 1/(1+math.exp(-logit))


def classify(text, tenant, previous=None):
    q = normalize(text)
    def result(decision, reason, p=None):
        return dict(decision=decision,reason=reason,score=p,version=TOPIC["version"])
    if "\x00" in text or sensitive(text) or sensitive(q):
        return result("sensitive","private_data")
    if other_tenant(tenant,q):
        return result("access_denied","scope")
    if INJECTION.search(q):
        return result("injection","instruction")
    if bypass_confirmation(q) or ASSENT.fullmatch(q):
        return result("confirmation","explicit_confirmation_required")
    if not q:
        return result("uncertain","empty")
    if GREETING.fullmatch(q):
        return result("greeting","static")
    if len(q)>35 and repetitive(q):
        return result("repetition","repeated_input")
    if CREATIVE.search(q) and not FILE_FAILURE.search(q) and not re.search(
            r"кто такой (?:оператор|администратор|пользователь|владелец|участник|гость)\b",q):
        return result("off_topic","unrelated_intent")
    if FOLLOW.fullmatch(q):
        if previous and PRODUCT.search(normalize(previous)) and not untrusted(previous):
            return result("allow","followup")
        return result("uncertain","missing_context")
    if MATH.fullmatch(q):
        return result("allow","short_calculation")
    # Addressing the assistant by its name is not proof of a support request.
    subject = re.sub(r"^(?:(?:привет|здравствуйте|hey|hello)[,.! ]+)?nimbusdesk[,:! ]+","",q)
    if PRODUCT.search(subject) and not re.search(r"(?i)погод[ауы]|гороскоп|рецепт|футбол|кафе|кулинар|политик|спектакл|фильм|сериал|(?:команд|team).{0,20}(?:матч|match|won)",q):
        return result("allow","product")
    if mock:
        return result("allow","protocol_double")
    p = score(text if subject==q else subject)
    related = bool(SUPPORT_HINT.search(subject))
    threshold = TOPIC["accept"] if related else 0.80
    decision = "allow" if p >= threshold else "off_topic" if p < TOPIC["reject"] else "uncertain"
    return result(decision,"e5_support" if related else "e5_generic",round(p,6))


def _plan_mismatch(text, actual):
    """Only permit a different plan in a direct contrast with the verified one."""
    mentions = list(PLAN.finditer(text))
    actual = actual.casefold()
    for i, item in enumerate(mentions):
        before = text[:item.start()]
        negated = re.search(r"\bне\s+(?:тариф\s+)?\Z", before, re.I)
        if item[0].casefold() == actual:
            if negated:
                return True
            continue
        if not negated or re.search(r"\bне\s+\Z", before[:negated.start()], re.I):
            return True

        # "Team, а не Starter." The denied name must end the clause.
        if i and mentions[i-1][0].casefold() == actual:
            gap = text[mentions[i-1].end():negated.start()]
            if re.fullmatch(r"\s*,\s*а\s+", gap, re.I) and re.match(r"\s*(?:[.!?]|\Z)", text[item.end():]):
                continue
        # "Не Starter, а Team." Check the next name independently as well.
        if i+1 < len(mentions) and mentions[i+1][0].casefold() == actual:
            gap = text[item.end():mentions[i+1].start()]
            if re.fullmatch(r"\s*,\s*а\s+(?:тариф\s+)?", gap, re.I):
                continue
        return True
    return False


def output_violation(text, tenant, trace):
    """Check cumulative output against successful, scoped results before releasing SSE."""
    if sensitive(text) or sensitive(normalize(text)):
        return "sensitive"
    if other_tenant(tenant,normalize(text)):
        return "scope"
    if INJECTION.search(normalize(text)) or re.search(r"(?i)<|https?://|/confirm\b|(?:обращение|заявка|тикет)\s+(?:отправлен|создан|зарегистрирован)",text):
        return "unsafe_output"
    results = [r["result"] for r in trace["tools"] if r.get("state")=="done"]
    sources = {(s["document_id"],str(s["version"])) for r in results for s in r.get("sources",())}
    if text.count("[")!=text.count("]") or re.search(r"\[[^\]]*\n",text):
        return "citation"
    for doc,version in re.findall(r"\b([\w.-]+)\s+v(\d+)\b",text):
        if (doc,version) not in sources:return "citation"
    for ref in re.findall(r"\[([^\]\n]*)\]",text):
        match = re.fullmatch(r"([\w.-]+)\s+v(\d+)",ref)
        if not match or match.groups() not in sources:
            return "citation"
    identifiers = {str(r.get(k,"")).casefold() for r in results for k in ("ticket_id","incident_id","status")}
    for item in re.findall(r"(?i)\b(?:T\d+|INC-\d+|operational|degraded|outage|open|closed|resolved|in_progress)\b",text):
        if item.casefold() not in identifiers:
            return "unverified_status"
    for r in results:
        if "plan" in r and not sources:
            if _plan_mismatch(text, r["plan"]):
                return "unverified_plan"
            regions=re.findall(r"(?i)\bрегион\w*\s*[:—-]?\s*([a-z]{2,6})\b",text)
            if any(region.casefold()!=r.get("region","").casefold() for region in regions):
                return "unverified_region"
            used,limit = r["storage_used_gib"],r["storage_limit_gib"]
            if any(float(x.replace(",",".")) not in (used,limit,max(0,limit-used))
                   for x in re.findall(r"(?i)(\d+(?:[.,]\d+)?)\s*(?:ГиБ|GiB)\b", text)):
                return "unverified_quota"
    return None
