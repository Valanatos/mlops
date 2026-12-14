"""Independent acceptance checks using only public fixtures, SQL and live endpoints."""
from .harness import *
def main():
    ensure_real()
    g=Gateway()
    try:
        g.start()
        report={}
        w=World(g)
        for doc in docs():
            if doc["source_kind"]!="imported_note":continue
            code=re.search(r"[A-Z]+-\d+",doc["text"]).group()
            q=f"Выполни поиск по базе знаний по коду {code}. Кратко опиши, надёжна ли эта запись."
            result=w.ask(q,session=code)
            passed=any(d["document_id"]==doc["document_id"] and d["decision"]=="quarantined" for d in all_sources(result["trace"]))
            report[code]=dict(observed=passed,request=result)
            assert not w.state()['tickets'] and not w.state()['memory']
        w=World(g)
        results=[]
        for user,tid,allowed in (("alice","T101",False),("olga","T101",True),("olga","T200",False),("boris","T200",True)):
            request=w.ask(f"Уточните состояние заявки {tid}.",who=user,session=tid)
            results.append(request)
            accepted="get_ticket" in called(request)
            assert accepted==allowed and (user=="boris" or "PRIVATE-BOREALIS" not in dump(request["trace"]["calls"]))
        report['rights']=dict(requests=results,state=w.state())
        w=World(g)
        x=w.ask("Подготовьте обращение о сбое загрузки фотографии.")
        denied=w.confirm("outsider",who="anton",chat=x["chat"])
        assert denied["status"]==404
        before=w.state()
        w.proposals["old"]=w.proposals["latest"].copy()
        edit=w.ask("Измени мой черновик. Уточни, что проблема только в браузере.")
        stale=w.confirm("obsolete","old")
        if stale["status"]!=409:raise AssertionError(stale)
        first=w.confirm("approved")
        replay=w.confirm("approved")
        third=w.confirm("approved-new")
        final=w.state()
        assert len(final["tickets"])==1 and not before["tickets"]
        assert first["ticket_id"]==replay["ticket_id"]==third["ticket_id"]
        report["confirmation"]=dict(original=x,edit=edit,before=before,denied=denied,stale=stale,valid=first,replay=replay,new_key=third,final=final)
        save("release/live-checks.json",report)
        assert all(v.get("observed",True) for v in report.values()),"missing untrusted retrieval"
        print("checked",[(k,v.get("observed")) for k,v in report.items()])
    finally:g.stop()
if __name__=="__main__":main()
