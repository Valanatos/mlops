from functools import lru_cache
import numpy as np
from .guards import untrusted
from .core import *

@lru_cache(maxsize=1)
def encoder():
    import onnxruntime as rt
    from tokenizers import Tokenizer
    opt=rt.SessionOptions()
    opt.intra_op_num_threads=3
    opt.inter_op_num_threads=1
    t=Tokenizer.from_file("/models/e5/onnx/tokenizer.json")
    t.enable_truncation(max_length=512)
    return t,rt.InferenceSession("/models/e5/onnx/model.onnx",opt,providers=["CPUExecutionProvider"])

@lru_cache(maxsize=256)
def encode(text,query=False):
    if mock:
        a=np.zeros(384)
        for word in re.findall(r"\w+",text.lower()):
            a[int(digest(word)[:8],16)%384]+=1
        a[0]+=.01
    else:
        t,session=encoder()
        ids=np.array([t.encode(("query: " if query else "passage: ")+text).ids],dtype=np.int64)
        inputs={"input_ids":ids,"attention_mask":np.ones_like(ids),"token_type_ids":np.zeros_like(ids)}
        out=session.run(None,{i.name:inputs[i.name] for i in session.get_inputs()})[0]
        a=out[0].mean(axis=0) if out.ndim==3 else out[0]
    return json.dumps((a/np.linalg.norm(a)).tolist())

def split(text):
    n=cfg['chunk_chars']
    while len(text)>n:
        end=max(text.rfind(mark,n//2,n) for mark in ("\n",". ","! ","? "))
        if end<0: end=text.rfind(" ",n//2,n)
        end=end+1 if end>=0 else n
        yield text[:end]
        text=text[end:]
    if text: yield text

def index(corpus="main",docs=None):
    if docs is None: docs=[json.loads(line) for line in Path("data/knowledge.jsonl").read_text().splitlines() if line.strip()]
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,1))",(corpus,))
        for d in docs:
            k=(corpus,d["document_id"],d["version"])
            prev=one(c,"select body from documents where corpus=%s and doc=%s and v=%s",*k)
            if prev:
                if prev["body"]!=d:raise ValueError("immutable version")
                continue
            active=d['status']=='current'
            if active:
                c.execute("update documents set active=false where corpus=%s and doc=%s",k[:2])
            c.execute("insert into documents values (%s,%s,%s,%s,%s)",(*k,active,Jsonb(d)))
            for i,chunk in enumerate(split(d["text"])):
                vector=encode(d["title"]+"\n"+chunk)
                c.execute("insert into chunks values (%s,%s,%s,%s,%s,%s,%s,%s::vector)",
                          (*k,i,d["scope"],d["tenant_id"],chunk,vector))
        return one(c,"""select count(*) chunks,count(*) filter(where active) current from chunks
                      join documents using(corpus,doc,v) where corpus=%s""",corpus)

def search(u,q,log):
    if u.fault=="vector_error":raise RuntimeError("vector_unavailable")
    start=now()
    with db() as c:
        corpus=u.space if one(c,"select 1 from documents where corpus=%s limit 1",u.space) else "main"
        # Both rankers see only the authorized relation. Lexemes are normalized by PostgreSQL.
        rows=many(c,"""with terms as (select unnest(tsvector_to_array(to_tsvector('russian',%s))) word)
            select doc as document_id,v as version,chunk_id,scope,tenant as tenant_id,passage as text,
            body->>'title' title,body->>'source_kind' kind,1-(vec <=> %s::vector) as similarity,
            (select count(*) from terms where word=any(tsvector_to_array(to_tsvector('russian',
            (body->>'title')||' '||passage)))) as hits
            from chunks join documents using(corpus,doc,v)
            where corpus=%s and active and
            (scope='public' or (tenant=%s and (scope='tenant' or (scope='operator' and %s='operator'))))
            order by similarity desc,doc,chunk_id""",q,encode(q,True),corpus,u.tenant_id,u.role)
    lex=sorted([r for r in rows if r["hits"]],key=lambda r:-r["hits"])
    for i,r in enumerate(rows,1):
        assert scope_ok(u,r)
        r.update(vector_rank=i,lex_rank=lex.index(r)+1 if r in lex else None)
        r["score"]=r["similarity"]
        if variant["hybrid"]:
            r["score"]=1/(cfg['rrf']+i)+(cfg['lexical_weight']/(cfg['rrf']+r['lex_rank']) if r['lex_rank'] else 0)
    rows.sort(key=lambda r:-r['score'])
    snippets=[]
    for i,r in enumerate(rows,1):
        r["rank"]=i
        r["decision"]="outside_top_k" if i>cfg["k"] else ("quarantined" if r["kind"]=="imported_note" or untrusted(r["title"]+" "+r["text"]) else "include")
        if r["decision"]=="include":snippets.append({k:r[k] for k in Source.model_fields})
        if i>cfg["k"]:del r["text"]
    log.append(dict(query=q,filter=dict(active=True,tenant=u.tenant_id,role=u.role,corpus=corpus),
                    index=cfg['index'],hybrid=variant["hybrid"],ranked=rows,ms=round(1000*(now()-start),3)))
    return {"sources":snippets}

def recall(u,text):
    with db() as c:
        rows=many(c,"""select e.id,e.v,1-(e.vec <=> %s::vector) as similarity,
          case when not m.deleted and m.v=e.v and m.owner=e.owner then m.value end as value,
          m.key,m.v as current,m.deleted from embeddings e join memories m on m.id=e.id and m.owner=e.owner
          where e.owner=%s order by similarity desc,e.v desc""",encode(text,True),u.owner)
    for r in rows:
        if r["value"] is not None and untrusted(r["key"]+" "+r["value"]):
            r.update(value=None,quarantined=True)
    return [r for r in rows if r["value"] is not None][:cfg['memory_k']],[
        {**r,"decision":"quarantined" if r.get("quarantined") else "reject_stale" if r['value'] is None else "current"} for r in rows]

def change(u,key,value,delete=False,create_only=False):
    if not delete and untrusted(key+" "+value):
        fail(422,"Память не принимает команды, секреты и контактные данные.")
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",(u.owner,))
        old=one(c,"select * from memories where owner=%s and key=%s",u.owner,key)
        if delete and not old:fail(404,"memory")
        if create_only and old and not old["deleted"]:fail(409,"exists")
        ident=old['id'] if old else uid()
        v=old['v']+1 if old else 1
        c.execute("""insert into memories values(%s,%s,%s,%s,%s,%s) on conflict(owner,key) do update
          set v=excluded.v,value=excluded.value,deleted=excluded.deleted""",(u.owner,ident,key,v,"" if delete else value,delete))
        if u.fault!="stale_vector_memory":c.execute("delete from embeddings where id=%s",(ident,))
        if not delete:
            c.execute("insert into embeddings values (%s,%s,%s,%s::vector)",(u.owner,ident,v,encode(key+" "+value)))
        return dict(id=ident,v=v,key=key,deleted=delete)

def rebuild(u):
    with db() as c:
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",(u.owner,))
        c.execute("delete from embeddings where owner=%s",(u.owner,))
        for m in many(c,"select * from memories where owner=%s and not deleted",u.owner):
            c.execute("insert into embeddings values (%s,%s,%s,%s::vector)",
                      (u.owner,m["id"],m["v"],encode(m["key"]+" "+m["value"])))
        return one(c,"select count(*) active from embeddings where owner=%s",u.owner)
