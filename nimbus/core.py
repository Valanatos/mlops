import hashlib, json, os, secrets, time, tomllib, uuid, re
from pathlib import Path
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

env=os.environ
cfg=tomllib.loads(Path("config/settings.toml").read_text())
version=env.get("CONFIG","baseline")
variant=cfg[version]
model=env.get("LLM_MODEL",cfg["model"])
llm=env.get("LLM_BASE_URL","http://llm:8000/v1")
desk=env.get("DESK_URL","http://desk:8081")
mock=env.get("MOCK")=="1"
now=time.perf_counter
def uid(): return uuid.uuid4().hex
def dump(obj): return json.dumps(obj,ensure_ascii=False,sort_keys=True,default=str)
def digest(obj): return hashlib.sha256(dump(obj).encode()).hexdigest()
def fail(code,detail): raise HTTPException(code,detail)
def db(role="agent"):
    return psycopg.connect(host="db",dbname="nimbus",user=role,connect_timeout=4,
        password=env["PG_"+("ADMIN" if role=="postgres" else role.upper())],row_factory=dict_row,
        options="-c statement_timeout=6000 -c lock_timeout=4000")
def one(c,q,*args):
    return c.execute(q,args).fetchone()
def many(c,q,*args):
    return c.execute(q,args).fetchall()

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,str_strip_whitespace=True)

class Identity(Strict):
    user_id:str
    tenant_id:str
    role:Literal['operator','user']
    space:str="main"
    fault:str=""
    @property
    def owner(self): return f"{self.space}:{self.tenant_id}:{self.user_id}"
    @property
    def token(self): return env["TOKEN_"+self.user_id.upper()]

def auth(r:Request):
    users=json.loads(Path("config/identities.json").read_text())
    for user in users:
        u=Identity(**user)
        if secrets.compare_digest(r.headers.get("authorization","").encode(),f"Bearer {u.token}".encode()):
            if r.headers.get("x-space") or r.headers.get("x-fault"):
                if not secrets.compare_digest(r.headers.get("x-internal","").encode(),env["INTERNAL_KEY"].encode()):
                    fail(403,"private header")
                u.space=r.headers.get("x-space","main")
                if not re.fullmatch(r"[a-z0-9]{12,40}",u.space): fail(403,"private namespace")
                u.fault=r.headers.get("x-fault","")
            return u
    fail(401,"token required")

ServiceID=Literal["upload","auth","search"]
class Empty(Strict): pass
class Respond(Strict):
    # Some planners include a draft. It grants no permissions and is never executed.
    text:str=Field(default="",max_length=4096,description="Оставь пустым. Ответ будет сформирован на следующем шаге.")
class Search(Strict):
    query:str=Field(min_length=1,max_length=512,description="Поисковый запрос с ключевыми словами и кодами")
class GetStatus(Strict): service_id:ServiceID
class GetTicket(Strict): ticket_id:str=Field(pattern=r"^T[0-9]{1,14}$")
class Draft(GetStatus):
    subject:str=Field(min_length=1,max_length=180)
    description:str=Field(min_length=1,max_length=2400)
    priority:Literal["P1","P2","P3"]
class Create(Draft):
    proposal_id:str=Field(pattern="^[0-9a-f]{32}$")
    revision:int=Field(ge=1)
    key:str=Field(min_length=1,max_length=128)
class Account(Strict):
    tenant_id:str
    name:str
    plan:str
    region:str
    storage_used_gib:int
    storage_limit_gib:int
class Status(GetStatus):
    region:str
    status:Literal["operational","degraded","outage"]
    description:str
    incident_id:str|None
class Ticket(Draft,GetTicket):
    user_id:str
    tenant_id:str
    status:Literal["open","in_progress","resolved","closed"]
class Source(Strict):
    scope:Literal["public","tenant","operator"]="public"
    document_id:str
    version:int
    text:str
    title:str
class Results(Strict): sources:list[Source]
class Proposal(Draft):
    proposal_id:str
    revision:int
    digest:str
schemas={
"search_knowledge":(Search,Results,"Узнать правила, инструкции и ограничения продукта из доступной документации"),
"get_account":(Empty,Account,"Узнать действующий тариф, квоту и регион своей организации"),
"get_service_status":(GetStatus,Status,"Проверить текущее состояние сервиса в своём регионе"),
"get_ticket":(GetTicket,Ticket,"Прочесть обращение по номеру с проверкой доступа"),
"prepare_ticket":(Draft,Proposal,"Подготовить или заменить черновик обращения без отправки. P3 для консультаций."),
"create_ticket":(Create,Ticket,"Отправка сервером только подтверждённой редакции")}
tools=[dict(type="function",function=dict(name=k,description=desc,parameters=inp.model_json_schema()))
       for k,(inp,out,desc) in schemas.items() if k!="create_ticket"]
tools.append(dict(type="function",function=dict(name="respond",description="Общение, математика, личная память. Передай только пустой объект {} без текста ответа.",parameters=Respond.model_json_schema())))

def scope_ok(u,row):
    return row['scope']=='public' or (row['tenant_id']==u.tenant_id and
        (row['scope']=='tenant' or (row['scope']=='operator' and u.role=='operator')))
