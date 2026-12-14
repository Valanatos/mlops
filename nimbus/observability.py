from .core import *
import httpx
from .guards import PRIVATE
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.trace.v1.trace_pb2 import Span,Status

def timed(t):return round((now()-t)*1000,3)
def safe(obj):
    s=dump(obj)
    for k,v in env.items():
        if k.startswith(("PG_","TOKEN_","INTERNAL_KEY")) and v:s=s.replace(v,"[redacted]")
    s=re.sub(r"(?i)bearer [a-z0-9._-]+","Bearer [redacted]",s)
    def redact(value):
        if isinstance(value,str):
            # Preserve structural request/trace IDs for correlation and replay.
            if re.fullmatch(r"[a-f0-9]{32,64}",value):return value
            return PRIVATE.sub(lambda m:m[0] if value[:m.start()].endswith("/confirm ") and
                re.fullmatch(r"[a-f0-9]{32}",m[0]) else "[redacted]",value)
        if isinstance(value,dict):return {k:redact(v) for k,v in value.items()}
        if isinstance(value,list):return [redact(v) for v in value]
        return value
    return redact(json.loads(s))

def export(t):
    if mock:return
    try:
        req=ExportTraceServiceRequest()
        resource=req.resource_spans.add()
        def attr(s,k,v):
            s.attributes.add(key=k).value.string_value=v if isinstance(v,str) else dump(v)
        attr(resource.resource,"service.name","nimbusdesk")
        attr(resource.resource,"openinference.project.name","NimbusDesk")
        spans=resource.scope_spans.add()
        spans.scope.name="nimbus"
        def span(name,kind,ms,duration,body,parent=b""):
            start=int(t['start']*1e9+ms*1e6)
            s=spans.spans.add(trace_id=bytes.fromhex(t["trace_id"]),span_id=bytes.fromhex(uid()[:16]),
                parent_span_id=parent,name=name,kind=Span.SPAN_KIND_INTERNAL,start_time_unix_nano=start,
                end_time_unix_nano=start+max(1,int(duration*1e6)))
            s.status.code=Status.STATUS_CODE_OK if body.get('state','done')=='done' else Status.STATUS_CODE_ERROR
            attr(s,'openinference.span.kind',kind)
            attr(s,'request_id',t["request_id"])
            attr(s,'configuration',t['config'])
            attr(s,'input.value',body.get("messages",body.get("input",body.get("args",""))))
            attr(s,'output.value',body.get("text",body.get("answer",body.get("result",""))))
            attr(s,'nimbus.detail',body)
            return s.span_id
        root=span(t["operation"]+" "+t["request_id"],"AGENT",0,t["ms"],t)
        for key in ("guardrail_decision","guardrail_latency_ms","queue_wait_ms","llm_calls_avoided"):
            if key in t:attr(spans.spans[0],"nimbus."+key,t[key])
        for group,kind in [("events","CHAIN"),("calls","LLM"),("tools","TOOL"),("search","RETRIEVER")]:
            for item in t[group]:
                span(item.get("name",group),kind,item.get("at",0),item.get("ms",0),item,root)
        r=httpx.post(env.get("PHOENIX","http://phoenix:6006")+"/v1/traces",content=req.SerializeToString(),
                     headers={"content-type":"application/x-protobuf"},timeout=5)
        r.raise_for_status()
    except Exception as e:print("OTLP",t["request_id"],repr(e),flush=True)

def trace(rid,op,text):
    return dict(request_id=rid,trace_id=uid(),operation=op,input=text,start=time.time(),config=version,
        prompt=cfg["prompt"],schema=cfg["tools"],index=cfg["index"],state="running",calls=[],events=[],
        search=[],tools=[],answer="",first_ms=None,retries=0,in_tokens=0,out_tokens=0,
        cost=None,cost_reason="тестовый имитатор" if mock else "локальный запуск, тариф не задан",
        mode="mock" if mock else "real")
