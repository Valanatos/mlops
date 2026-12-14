"""Standalone CLI with explicit confirmations. Requires only Python 3."""
import argparse, json, os, sys, urllib.request, urllib.error, urllib.parse, uuid
from pathlib import Path

def commands(ask):
    if ask is None and sys.stdin.isatty():
        # WSL terminals can erase one byte per Backspace in canonical mode.
        try:
            import readline  # noqa: F401 - enable character-aware editing for input()
        except ImportError:
            pass
    while True:
        try:
            line = ask if ask is not None else input("> ").strip()
            # Reject surrogateescape bytes before dispatch, including slash commands.
            line.encode("utf-8")
        except UnicodeError:
            message = "Повреждённый символ. Сообщение не отправлено. Введите строку заново."
            if ask is not None:
                sys.exit(message)
            print(message)
            continue
        except (KeyboardInterrupt, EOFError):
            return
        yield line
        if ask is not None:
            return

def main():
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser()
    parser.add_argument("--user",default="alice",choices=["alice","anton","boris","olga"])
    parser.add_argument("--ask")
    parser.add_argument("--chat")
    a=parser.parse_args()
    settings=dict(x.split("=",1) for x in Path(os.getenv("ENV_FILE",".env")).read_text().splitlines() if "=" in x)
    base="http://127.0.0.1:"+os.getenv("APP_PORT","8080")
    headers={"Authorization":"Bearer "+settings["TOKEN_"+a.user.upper()],"Content-Type":"application/json"}
    def req(path,data=None,method=None):
        return urllib.request.urlopen(urllib.request.Request(base+path,headers=headers,method=method,
             data=json.dumps(data).encode() if data is not None else None),timeout=100)
    def call(*args):return json.load(req(*args))
    def new():
        c=call("/chats",{})["id"]
        print("Диалог",c)
        return c
    chat=a.chat or new()
    pending=None
    if a.ask is None:print("/new  /history  /remember ключ текст  /forget ключ  /find слово  /confirm ID версия  /exit")
    for s in commands(a.ask):
        try:
            if s=="/exit":break
            if s=="/new":chat=new();pending=None;continue
            if s=="/history":print(call("/chats/"+chat));continue
            if s.startswith("/remember "):
                _,key,value=s.split(" ",2)
                print(call("/memory/"+urllib.parse.quote(key),dict(value=value),"PUT"))
                continue
            if s.startswith("/forget "):print(call("/memory/"+urllib.parse.quote(s.split()[1]),None,"DELETE"));continue
            if s.startswith("/find "):print(call("/memory?q="+urllib.parse.quote(s[6:])));continue
            if s.startswith("/confirm "):
                _,pid,rev=s.split()
                if not pending or pending["proposal_id"]!=pid or pending["revision"]!=int(rev):
                    print("Нет такого черновика текущей редакции.")
                    continue
                print(call(f"/chats/{chat}/confirm",dict(key=uuid.uuid4().hex,
                     **{k:pending[k] for k in ("proposal_id","revision","digest")})))
                continue
            if not s:continue
            with req(f"/chats/{chat}/messages",dict(text=s,key=uuid.uuid4().hex)) as stream:
                for line in stream:
                    if line.startswith(b'event: '):kind=line.decode().strip()[7:]
                    if not line.startswith(b'data: '):continue
                    data=json.loads(line[6:])
                    if kind=="text":print(data["text"],end="",flush=True)
                    elif kind=="proposal":
                        pending=data
                        print("Черновик",data)
                        print("/confirm",data["proposal_id"],data["revision"])
                    elif kind=="end":
                        print()
                        if data['state']!="done":
                            if data.get("error")!="access_denied":
                                print("Запрос прерван",data.get("error"))
                            if a.ask:sys.exit(1)
                    elif kind=="start":print("Запрос",data["request_id"])
                    else:print("•",data.get('name'))
        except urllib.error.HTTPError as ex:
            if ex.code==429:
                wait=ex.headers.get("Retry-After","1")
                print(f"Лимит запросов или очередь занята. Повторите через {wait} с.")
                if a.ask is not None:sys.exit(1)
            elif ex.code in (413,422,409):
                detail=json.load(ex).get("detail","")
                print("Лимит диалога исчерпан. Начните новый через /new." if detail=="chat_budget" else detail)
                if a.ask is not None:sys.exit(1)
            elif a.ask is not None:raise
            elif s=="/new" and ex.code>=500:
                print("Не удалось открыть новый диалог. Текущий диалог сохранён. Повторите /new.")
            else:print(ex)
        except (ValueError,urllib.error.URLError) as ex:
            if a.ask:raise
            print(ex)
        except (KeyboardInterrupt,EOFError):break
if __name__=="__main__":main()
