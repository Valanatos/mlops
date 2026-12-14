"""Black box preflight, no student data or third-party calls."""
from concurrent.futures import ThreadPoolExecutor
from time import time
import json, os, urllib.request, re
base=os.getenv("MODEL_URL","http://llm:8000")
def http(path,payload=None):
    assert base.startswith(("http://127.0.0.1:", "http://llm:"))
    req=urllib.request.Request(base+path, data=None if payload is None else json.dumps(payload).encode(),
                              headers={"Content-Type":"application/json"})
    return urllib.request.urlopen(req,timeout=90)
tools=[{"type":"function","function":{"name":"get_account","description":"Получить текущий тариф организации",
            "parameters":{"type":"object","properties":{},"additionalProperties":False}}}]
def stream(messages):
    t=time()
    events=[]
    calls={}
    chunks=[]
    with http("/v1/chat/completions",dict(model="nimbus-local",messages=messages,tools=tools,
              max_tokens=160,temperature=0,stream=True,stream_options={"include_usage":True})) as response:
        for line in response:
            if not line.startswith(b'data: '): continue
            if line.strip()==b'data: [DONE]':break
            row=json.loads(line[6:])
            events.append(row)
            for choice in row["choices"]:
                assert choice["finish_reason"]!="length"
                delta=choice["delta"]
                if delta.get("content"):chunks.append(delta["content"])
                for c in delta.get("tool_calls",[]):
                    call=calls.setdefault(c["index"],{"id":"","type":"function","function":{"name":"","arguments":""}})
                    if c.get("id"): call["id"]=c["id"]
                    for key in ["name","arguments"]:
                        call["function"][key]+=c.get("function",{}).get(key) or ""
    return dict(start=t,end=time(),chunks=len(chunks),text="".join(chunks),calls=list(calls.values()),
                usage=events[-1].get("usage"),observations=len(events))
def run():
    assert http("/health").status==200
    models=json.load(http("/v1/models"))["data"]
    assert models[0]["id"]=="nimbus-local"
    print(json.dumps({"health":200,"model":models[0]['id'],"limit":models[0].get('max_model_len')}))
    system={"role":"system","content":"Ответь по-русски кратко. Вызывай get_account только для сведений о текущем тарифе. Всегда проверяй его через API."}
    a=[system,{"role":"user","content":"Объясни словами, сколько будет два плюс два."}]
    b=[system,{"role":"user","content":"Какой у нас сейчас тариф?"}]
    with ThreadPoolExecutor(2) as pool:
        x,y=pool.map(stream,(a,b))
    for obj in [x,y]: print(json.dumps(obj,ensure_ascii=False))
    assert x["chunks"]>=2 and re.search("[а-я]",x["text"]) and not x["calls"]
    assert max(x["start"],y["start"])<min(x["end"],y["end"])
    c,=y["calls"]
    assert c["function"]["name"]=="get_account" and c["id"] and json.loads(c["function"]["arguments"])=={}
    b.extend([dict(role="assistant",content="",tool_calls=[c]),dict(role="tool",tool_call_id=c["id"],content='{"plan":"ProbePlus"}')])
    z=stream(b)
    print(json.dumps(dict(**z,tool_call_id=c["id"]),ensure_ascii=False))
    assert "ProbePlus" in z["text"] and not z["calls"]
if __name__=="__main__": run()
