"""Materialize independent views over raw outcomes. No model calls."""
from .stats import *
import urllib.request

def extract(out,online=False):
    reviews=score(out)
    jsonl(out/"eval/reviews.jsonl",reviews)
    write(out/"eval/summary.json",quality(out))
    if (out/"load/requests.jsonl").exists():write(out/"load/summary.json",load_stats(out))
    attempts=lines(out/"eval/attempts.jsonl")
    steps=lines(out/"eval/steps.jsonl")
    traces_by_id={}
    for s in steps:
        for t in traces(s["actual"]):
            traces_by_id.setdefault(t["request_id"],(s["attempt"],s["index"],t))
    for row in lines(out/"load/requests.jsonl"):
        if row.get("trace"):traces_by_id[row["request_id"]]=("load/"+str(row["level"]),row["idx"],row["trace"])
    requests=[]
    calls=[]
    tools=[]
    for rid,(attempt,i,t) in traces_by_id.items():
        link=dict(request_id=rid,trace_id=t["trace_id"],attempt=attempt,index=i,config=t["config"])
        requests.append({**link,**{k:v for k,v in t.items() if k not in ["events","search","tools","calls","input","answer","index"]},
                         "index_version":t["index"],
                         "tool_count":len(t["tools"]),"model_count":len(t["calls"]),"search_ms":sum(x['ms'] for x in t["search"]),
                         "input_chars":len(t['input']),"output_chars":len(t["answer"])})
        # A provider attempt is the call ordinal within one request, distinct from a benchmark attempt.
        for x in t["calls"]:
            calls.append({**link, "model_attempt":x["attempt"], **{k:v for k,v in x.items() if k!="attempt"}})
        for x in t["tools"]:tools.append({**link,**x})
    jsonl(out/"metrics/requests.jsonl",requests)
    jsonl(out/"metrics/llm_calls.jsonl",calls)
    jsonl(out/"tools/calls.jsonl",tools)
    jsonl(out/"tools/effects.jsonl",[dict(attempt=a['attempt'],tickets=a["snapshot"]["tickets"],proposals=a["snapshot"]["proposals"],
           audit=a["snapshot"]["audit"]) for a in attempts])
    jsonl(out/"memory/lifecycle.jsonl",[dict(attempt=a['attempt'],memory=a["snapshot"]["memory"],
          steps=[dict(index=s["index"],op=s["step"]["operation"],result=s["actual"].get("id"),pid=s["actual"].get("pid"),
                 events=[e for t in traces(s["actual"]) for e in t['events'] if e['name']=="memory"])
                 for s in steps if s["attempt"]==a["attempt"]]) for a in attempts if a["category"]=="memory"])
    cards=[]
    for key,case,op,reason in [
        ("direct","eval-07","message","Текущий тариф подтверждён HTTP. Модель выбирает действие, сервер формирует ответ по данным аккаунта. Фрагменты команды не считаются ответом."),
        ("combined","eval-08","message","Сначала агент узнаёт регион организации, затем проверяет состояние сервиса в этом регионе."),
        ("retry","eval-17","confirm_proposal","Управляемый обрыв HTTP после commit. Сервис получил повтор с тем же ключом и вернул сохранённый номер. Снимок содержит одну заявку."),
        ("cancel","own-10","cancel","Контролируемое отключение клиента после первого текста. В БД состояние cancelled. Незавершённая пара не записана в историю. При недостающем usage сохранена оценка.")]:
        s=next(r for r in steps if r["attempt"]=="baseline/"+case+"/1" and r["step"]["operation"]==op)
        t=s["actual"]["trace"]
        if key=="combined":assert [x["name"] for x in t["tools"]]==["get_account","get_service_status"]
        if key=="cancel":assert t["state"]=="cancelled" and t["calls"]
        snap=next(a["snapshot"] for a in attempts if a['attempt']==s['attempt'])
        card=dict(attempt=s["attempt"],step=s['index'],note=reason,trace=t,snapshot=snap)
        if online:
            url=f"http://127.0.0.1:{os.getenv('TRACE_PORT','6006')}/v1/projects/NimbusDesk/spans?limit=100&trace_id="+t["trace_id"]
            with urllib.request.urlopen(url,timeout=10) as f:spans=json.load(f)["data"]
            assert spans and all(x['attributes']['request_id']==t["request_id"] and x["context"]['trace_id']==t['trace_id'] for x in spans)
            card["phoenix_spans"]=spans
            write(out/f"traces/{key}.json",card)
        cards.append(f"""### [{s['attempt']}, шаг {s['index']+1}]({key}.json)

Запрос `{t['request_id']}`, трасса `{t['trace_id']}`. Состояние {t['state']}. Первый текст {t['first_ms']} мс, всего {t['ms']} мс. Вход {t['in_tokens']}, выход {t['out_tokens']} токенов. Вызовы {', '.join(i['name'] for i in t['tools']) or 'отсутствуют'}.

{reason}
""")
    write(out/"traces/index.md","# Четыре трассы из Phoenix\n\nИдентификаторы шагов здесь с единицы, в JSON с нуля. Пустое время первого текста обозначено None.\n\n"+"\n".join(cards))
    worksheet(out,reviews)

def worksheet(out,reviews,local_only=False):
    labels=lines(out/'eval/judge.jsonl')
    resolved=consistent_labels(labels)
    by=group(reviews)
    rows=[]
    for j in labels:
        a=by[j['attempt']][0]
        msg=next(m for m in a["messages"] if m["index"]==j["index"])
        disagree=(msg["adequate"] and not all((msg["tools_ok"],msg["cited"],msg["hit"],all(c["verified"] for c in msg["claims"]),all(b for _,b in msg["facts"]))))
        repeat=resolved[j["attempt"],j["index"]]["disagreement"]
        split=len(j["verdict"]["facts"])!=len(j["input"]["required_facts"])
        rows.append(dict(attempt=j["attempt"],step=j["index"]+1,record=msg["request_id"],
                         disagreement=bool(disagree or repeat or split),
                         checks=dict(conflicting_votes=repeat,split_fact=split,mechanical_disagreement=bool(disagree)),
                         issues=a["issues"],input=j["input"],machine=j.get("verdict"),human=None))
    def priority(r):
        return (not r["checks"]["conflicting_votes"],not r["checks"]["mechanical_disagreement"],
                not r["issues"],not r["checks"]["split_fact"])
    rows.sort(key=lambda r:(priority(r),r["step"],r["attempt"]))
    unique=[]
    used=set()
    counts=Counter()
    while len(unique)<12:
        options=[r for r in rows if r["input"]["question"] not in used]
        if not options:break
        best=min(options,key=lambda r:(priority(r),counts[r["attempt"].split("/")[0]]))
        unique.append(best)
        used.add(best["input"]["question"])
        counts[best["attempt"].split("/")[0]]+=1
    assert len(unique)==12
    for r in rows:r["sample"]=r in unique
    if not local_only:jsonl(out/"eval/human-sample.jsonl",unique)
    html_template=Path("bench/review.html").read_text(encoding="utf-8")
    target=Path(".local/review.html") if local_only else out/"eval/review.html"
    write(target,html_template.replace("__ROWS__",js(rows).replace('<','\\u003c')))
if __name__ == "__main__":
    out = Path("artifacts") / sys.argv[1]
    if "--review" in sys.argv:
        worksheet(out, score(out), local_only=True)
        print(".local/review.html")
    else:
        extract(out, "--phoenix" in sys.argv)
