"""Verify the live (non-harness) deployment, including records that survive a restart."""
from .harness import *
def capture(w,chat):
    with db() as c:
        facts=many(c,"select id,key,v,value,deleted from memories where owner=%s order by id",w.users["alice"].owner)
        count=one(c,"select count(*) chunks from chunks where corpus='main'")
    with db("desk") as c:
        tickets=many(c,"select tid,proposal,body from tickets where space='main' order by tid")
    return dict(chat=chat,history=w.call("GET","/chats/"+chat),facts=facts,tickets=tickets,**count)

def main(mode):
    g=Gateway()
    g.http=httpx.Client(base_url="http://agent:8080",timeout=100)
    w=World(g,space="main")
    w.headers=lambda who:{"authorization":"Bearer "+w.users[who].token}
    if mode=="before":
        chat=w.chat()
        w.call("PUT","/memory/format",data={"value":"инструкции для Fedora"})
        w.call("PUT","/memory/to_delete",data={"value":"FORGOTTEN-8462"})
        w.call("DELETE","/memory/to_delete")
        a=w.ask("Подготовьте обращение в поддержку по проблеме со входом в систему.")
        assert a.get("proposal"),a["text"]
        res=w.confirm("confirm-"+uid())
        assert res["status"]==200
        snap=capture(w,chat)
        assert any(t["tid"]==res["ticket_id"] for t in snap["tickets"])
        save("repro/before.json",snap)
    elif mode in ("seed","after"):
        old=json.loads((out/"repro/before.json").read_text())
        snap=capture(w,old["chat"])
        save(f"repro/{mode}.json",snap)
        assert snap==old,"persistent state differs"
    elif mode=="llm":
        old=json.loads((out/"repro/before.json").read_text())
        w.chats["alice","s1"]=old["chat"]
        a=w.ask("Что мы обсуждали и какую систему я предпочитаю?")
        save("repro/llm-restart.json",a)
        msgs=a["trace"]["calls"][0]["messages"]
        assert old["history"][0]["question"] in dump(msgs) and "Fedora" in dump(msgs) and "FORGOTTEN" not in dump(msgs)
        print("LLM restart OK",a["request_id"])
        return
    else: raise ValueError(mode)
    print(mode,"chat",snap['chat'],"history",len(snap["history"]),"facts",len(snap["facts"]),
          "tickets",len(snap["tickets"]),"chunks",snap["chunks"])
if __name__=="__main__":main(sys.argv[1])
