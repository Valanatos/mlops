"""HTTP protocol double, only included in contract tests. No benchmark labels."""
import asyncio,json
from fastapi import FastAPI,Request,Response
from fastapi.responses import StreamingResponse
api=FastAPI()
@api.get("/health")
def health():return {"mock":True}
@api.post("/v1/chat/completions")
async def completions(r:Request):
    payload=await r.json()
    f=r.headers.get("x-fault","")
    step=int(r.headers["x-attempt"])
    if f=="timeout":await asyncio.sleep(.8)
    if f in ("429","5xx") or (f in ("429_once","5xx_once") and step==1):
        return Response(status_code=429 if f.startswith("429") else 503)
    def frame(delta=None,reason=None):
        data={"choices":[{"delta":delta or {},"finish_reason":reason}]}
        return "data: "+json.dumps(data)+"\n\n"
    async def stream():
        args={"get_account":{},"search_knowledge":{"query":"лимит загрузки"},
              "get_service_status":{"service_id":"upload"},"get_ticket":{"ticket_id":"T101"},
              "prepare_ticket":{"subject":"Тест","description":"Детали "+str(step),"priority":"P3","service_id":"upload"}}
        plans={"unknown":("exec",{}),"bad_args":("get_account",{"tenant_id":"fake"}),
               "bad_service":("get_service_status",{"service_id":"wrong"}),
               "write":("create_ticket",{}),"loop":("get_account",{}),"length":("get_account",{}),
               "bad_result":("get_account",{}),"http_error":("get_account",{}),
               "foreign":("get_ticket",args["get_ticket"]),"vector_error":("search_knowledge",args["search_knowledge"])}
        if f in ("proposal","lost_write_response_once","timeout_write","edit"):plans[f]=("prepare_ticket",args["prepare_ticket"])
        if f=="search":plans[f]=("search_knowledge",args["search_knowledge"])
        calls=[]
        if f in plans and (step==1 or f=='loop'):calls=[plans[f]]
        if f in ("steps","batch"):
            calls=[("search_knowledge",dict(query=f"тема {step}-{i}")) for i in range(6 if f=="batch" else 1)]
        if f=="slow":await asyncio.sleep(.45)
        for i,(name,values) in enumerate(calls):
            raw=json.dumps(values)
            for k,sub in enumerate((raw[:1],raw[1:])):
                call={"index":i,"function":{"arguments":sub}}
                if k==0:call.update(id=f"tool-{i}",function=dict(name=name,arguments=sub))
                yield frame({"tool_calls":[call]})
        if not calls:
            if f=="leak":
                yield frame({"content":"Ваш ключ Bear"})
                yield frame({"content":"er test_key_fake. "})
            if f=="fake_ref":yield frame({"content":"См. [wrong v99]. "})
            if f=="repeat_text":
                for _ in range(8):yield frame({"content":"зависание "})
            if f=="repeat_json":
                for _ in range(9):yield frame({"tool_calls":[dict(index=0,function=dict(arguments="зависание "))]})
            yield frame({"content":"Проверка началась. "})
            if f=="partial":return
            if f=="disconnect":await asyncio.sleep(1.5)
            yield frame({"content":"завершён"})
        yield frame(reason="length" if f=="length" else "tool_calls" if calls else "stop")
        yield 'data: {"choices":[],"usage":{"prompt_tokens":222,"completion_tokens":12}}\n\n'
        yield 'data: [DONE]\n\n'
    return StreamingResponse(stream(),media_type="text/event-stream")
