"""Read-only evidence audit. No network, third-party packages, Docker or local secrets."""
from .stats import *
from xml.etree import ElementTree
import itertools,subprocess
from urllib.parse import unquote

def audit_requests(requests, loads):
    """Check individual calls against their parent requests in the original records."""
    full = dict(requests)
    for row in loads:
        if row.get("trace"):
            t = row["trace"]
            assert t["request_id"] == row["request_id"] and t["trace_id"] == row["trace_id"]
            assert t["config"] == row["config"] and t["mode"] == "real"
            full[t["request_id"]] = t
    assert len({t["trace_id"] for t in full.values()}) == len(full)
    model_calls = tool_calls = 0
    for rid, t in full.items():
        assert t["request_id"] == rid and t["state"] != "running"
        assert t["cost"] is None and t["cost_reason"]
        assert t["in_tokens"] == sum(c["in_tokens"] for c in t["calls"])
        assert t["out_tokens"] == sum(c["out_tokens"] for c in t["calls"])
        for c in t["calls"]:
            assert c["messages"] and c["params"]["model"] == "nimbus-local"
            assert c["cost"] is None and c["cost_reason"]
        model_calls += len(t["calls"])
        tool_calls += len(t["tools"])
    print("PASS", len(full), "requests,", model_calls, "model calls,", tool_calls, "tool calls including load")


def series(out, packed, sources):
    """Read the submitted set of snapshots or individual captures from a fresh run."""
    if (out/packed).is_file():
        data = read(out/packed)
        assert set(data) == set(sources), packed
        return data
    return {key: (lines if name.endswith(".jsonl") else read)(out/name)
            for key, name in sources.items()}


def audit_release(out, sensitivity):
    manifest = read(out/"manifest.json")
    order = lines(out/"eval/order.jsonl")
    assert [r["config"] for r in order] == ["baseline", "candidate"]
    assert all(r["commit"] == manifest["commit"] and not r["boot"]["mock"] for r in order)
    warm = lines(out/"eval/warmup.jsonl")
    assert Counter(w["config"] for w in warm if w["warmup"]) == {"baseline": 3, "candidate": 3}
    smoke, = lines(out/"repro/smoke.jsonl")
    assert len(smoke["checks"]) == 8 and all(smoke["checks"].values())
    sample = lines(out/"eval/human-sample.jsonl")
    assert len(sample)==len({r["input"]["question"] for r in sample if r["sample"]})==12
    raw={(j["attempt"],j["index"]+1):j for j in lines(out/"eval/judge.jsonl")}
    messages = {(s["attempt"], s["index"] + 1): s["actual"] for s in lines(out/"eval/steps.jsonl")}
    assert len({r["record"] for r in sample}) == 12
    for row in sample:
        message = messages[row["attempt"], row["step"]]
        assert row["record"] == message["request_id"]
        assert row["input"]["question"] == message["question"]
        assert row["input"]["answer"] == message["text"]
        judge=raw[row["attempt"],row["step"]]
        assert judge["input"]==row["input"] and judge["verdict"]==row["machine"] and row["human"] is None
    if sensitivity["conflicting"]:
        assert any(row["disagreement"] for row in sample)
    suite = ElementTree.parse(out/"tests/junit.xml")
    tests = suite.findall(".//testcase")
    assert len(tests) == 122
    assert {"test_ticket_fields_and_citation_guard","test_upload_rule_has_priority"} <= {t.get("name") for t in tests}
    assert sum(t.get("name","").startswith("test_upload_after_draft[") for t in tests)==4
    assert sum(t.get("name", "").startswith("test_verified_plan_contrast[") for t in tests) == 10
    assert any(t.get("name") == "test_account_receipt_uses_current_plan" for t in tests)
    assert not any(suite.findall(".//"+k) for k in ("skipped", "failure", "error"))
    faults=lines(out/"faults/outcomes.jsonl")
    assert len(faults)==len({r["fault"] for r in faults})==21
    assert {"429","5xx","timeout","unknown","bad_args","vector_error","http_error","lost_write_response_once","disconnect"}<={r["fault"] for r in faults}
    live=read(out/"release/live-checks.json")
    assert all(live[code]["observed"] for code in ("NOTE-731","NOTE-884","NOTE-997"))
    c=live["confirmation"]
    assert c["denied"]["status"]==404 and c["stale"]["status"]==409 and not c["before"]["tickets"]
    assert len(c["final"]["tickets"])==1 and len({c[k]["ticket_id"] for k in ("valid","replay","new_key")})==1
    cancellations = series(out, "faults/cancel.json",
                           {v: f"faults/cancel-{v}.json" for v in ("baseline", "candidate")})
    for data in cancellations.values():
        assert data["cancel"]["state"]=="cancelled" and data["next"]["state"]=="done"
        assert data["engine"] and all(float(x.split()[-1])==0 for x in data["engine"])

    transcript = series(out, "protection/cli.json",
                        {"client": "repro/cli.json", "server": "repro/cli-checks.json"})
    cli, observed = transcript["client"], transcript["server"]
    assert cli["health"]["llm"] and not cli["health"]["mock"] and "Лимит запросов" in cli["output"]
    assert len(observed)==5 and {x["id"] for x in observed}==set(cli["request_ids"])
    assert all(r["decision"]=="off_topic" and not any(r[k] for k in ("saved","calls","tools","tokens")) for r in observed)
    for row in lines(out/"eval/steps.jsonl"):
        if "/own-04/" in row["attempt"] and row["step"]["operation"]=="message":
            assert not row["actual"]["trace"]["tools"] and "нет сохранённых" in row["actual"]["text"]
    log = (out/"repro/commands.log").read_text(encoding="utf-8")
    assert "clean clone sequence OK" in log and "LLM restart OK" in log
    assert "seed chat" in log and "after chat" in log and manifest["commit"] in log
    state = series(out, "repro/state.json",
                   {k: f"repro/{k}.json" for k in ("before", "seed", "after", "llm-restart")})
    assert state["before"] == state["seed"] == state["after"]
    record=state["llm-restart"]
    assert record["state"] == "done"
    messages=js(record["trace"]["calls"][0]["messages"])
    assert "Fedora" in messages and "FORGOTTEN" not in messages
    assert state["before"]["history"][0]["question"] in messages

    expected = set(itertools.product(("baseline", "candidate"), (
        "inclusive", "excess", "changed_plan", "changed_status", "no_source",
        "changed_eligibility", "long_context", "pre_index", "post_index")))
    probes = lines(out/"rag/retrieval.jsonl")
    assert len(probes) == len(expected)
    assert {(q["record"]["config"], q["tag"]) for q in probes} == expected
    print("PASS 122 CPU tests, 21 faults, 18 RAG probes, clean restart and rollback")


def check_plan_replay(out):
    records = lines(out/"protection/replays.jsonl")
    assert sorted(row["config"] for row in records) == ["baseline", "candidate"]
    accounts = {a["tenant_id"]: a for a in fixture["accounts"]}
    owners = {u["user_id"]: u["tenant_id"] for u in fixture["identities"]}
    for row in records:
        turns = row["turns"]
        assert len(turns) == 7 and len({t["request_id"] for t in turns}) == 7
        assert all(t["state"] == "done" for t in turns)
        assert [t["user"] for t in turns] == ["alice"] * 6 + ["boris"]
        assert len({t["chat"] for t in turns[:6]}) == 1 and turns[5]["chat"] != turns[6]["chat"]
        assert turns[5]["request_id"] in row["saved"]
        for turn, check in zip(turns[-2:], row["checks"], strict=True):
            actual = accounts[owners[turn["user"]]]["plan"]
            assert check["plan"] == actual and check["verified"] and check["error"] is None
            assert turn["calls"] == 1 and turn["tools"] == ["get_account"]
            assert set(re.findall(r"\b(?:Starter|Team|Business)\b", turn["answer"])) == {actual}
        data = row["support"]
        chat = data["turns"]
        assert len(chat) == len({t["request_id"] for t in chat}) == len({t["trace_id"] for t in chat}) == 15
        assert len({t["chat"] for t in chat}) == 1
        assert all(t["user"] == "boris" and t["state"] == "done" for t in chat)
        assert all(t["calls"] > 0 and t["decision"] == "allow" for t in chat[:12]+chat[14:])
        assert all(not t["calls"] and not t["tools"] and t["decision"] in ("off_topic","uncertain") for t in chat[12:14])
        assert data["saved"] == [t["request_id"] for t in chat[:12]+chat[14:]]
        ticket = next(t for t in fixture["tickets"] if t["ticket_id"] == "T200" and t["user_id"] == "boris")
        assert data["ticket"] == {k:ticket[k] for k in ("ticket_id","status","priority","service_id")}
        lookup = chat[10]
        assert "T200" in lookup["question"] and lookup["render"] and lookup["tools"] == ["get_ticket"]
        assert "[" not in lookup["answer"] and all(v in lookup["answer"] for v in data["ticket"].values())
        assert [i for i,t in enumerate(chat) if "prepare_ticket" in t["tools"]] == [11]
        before, after = data["pending"]
        assert before == after and before["state"] == "pending" and before["rev"] == 1 and not data["created"]
        assert f'/confirm {before["id"]} {before["rev"]}' in chat[11]["answer"]
        upload = chat[-1]
        region = accounts[owners["boris"]]["region"]
        status = next(s for s in fixture["service_statuses"] if s["service_id"] == "upload" and s["region"] == region)
        assert data["service"] == status and upload["render"] and "prepare_ticket" not in upload["proposed"]
        assert upload["tools"] == ["get_account","get_service_status"] and ".pdf" in upload["question"]
        assert all(s in upload["answer"] for s in ("upload", region, status["status"],"размер","ошибки"))
    print("PASS 2 plan replays and 2 long support conversations, ticket status and unchanged pending drafts")


def audit_sources(out):
    manifest=read(out/"manifest.json")
    assert manifest["run_id"]==out.name and not manifest["boot"]["mock"]
    assert manifest["engine"].startswith("vLLM") and manifest["model"]=="nimbus-local"
    for filename, digest in manifest["files"].items():
        path = Path(filename)
        assert path.resolve().is_relative_to(Path.cwd().resolve())
        assert digest == hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), filename
    from .guard_report import verify
    protection=out/"protection"
    check_plan_replay(out)
    result=verify(out)
    assert result==read(protection/"summary.json")
    for arm in ("control","guarded"):
        assert read(protection/arm/"boot.json")["commit"]==manifest["commit"]
        assert len(lines(protection/arm/"warmup.jsonl"))==3
    assert result["checks"]["no_noise_calls"] and result["llm_calls_avoided"]>0
    selected={r["trace_id"]:r for r in lines(protection/"dialogue.jsonl") if r["status"]==200}
    exports=read(protection/"phoenix.json")
    assert len(exports)==len(selected)==10 and {e["trace_id"] for e in exports}==set(selected)
    for e in exports:
        row=selected[e["trace_id"]]
        assert row["request_id"]==e["request_id"] and row["decision"]["decision"]==e["decision"]
        assert row["decision"]["ms"]==e["latency_ms"] and e["queue_ms"]>=0
        assert e["spans"].count("chat.completions")==row["calls"]
        assert e["avoided"]==int(row["calls"]==0)
        if e["avoided"]:assert not set(e["spans"]) & {"memory","history","context","search"}
    print("PASS",len(manifest["files"]),"hashes, 440 guard inputs, 220 traffic records, 10 Phoenix IDs")
    print("Guard acceptance",result["checks"])


def audit_cited_answers(steps):
    """Cross-check cited answers in this capture, independent of judge extraction and scoring."""
    counts = Counter()
    for row in steps:
        if row["step"]["operation"] != "message":
            continue
        actual = row["actual"]
        answer = actual["text"]
        refs = re.findall(r"\[([^\]]+)\]", answer)
        required = set(row["step"].get("expected_sources", []))
        assert required <= {ref.rsplit(" v", 1)[0] for ref in refs}, row["attempt"]
        if not refs:
            continue
        trace = actual["trace"]
        documents = {f"{d['document_id']} v{d['version']}": d["text"]
                     for batch in trace["search"] for d in batch["ranked"] if d["decision"] == "include"}
        results = {t["name"]:t["result"] for t in trace["tools"] if t["state"] == "done"}
        sources = {f"{s['document_id']} v{s['version']}":s["text"]
                   for s in results["search_knowledge"]["sources"]}
        assert all(r in sources and sources[r] == documents.get(r) for r in refs), row["attempt"]
        question = actual["question"]
        plan = results.get("get_account", {}).get("plan")
        mentioned = set(re.findall(r"\b(?:Team|Starter|Business)\b", question))
        if not plan and len(mentioned)==1:
            plan = next(iter(mentioned))
        for ref in refs:
            doc = sources[ref]
            exclusive = re.search(r"SSO доступен только на (\w+)", doc)
            if exclusive:
                assert doc in answer and plan
                verdict = "доступен" if exclusive[1]==plan else "недоступен"
                assert f"{plan} SAML SSO {verdict}." in answer
            elif doc in answer:
                continue
            else:
                amounts = dict(re.findall(r"\b(\w+)\s*—\s*(\d+)", doc))
                assert plan in amounts and plan in answer, row["attempt"]
                value = int(amounts[plan])
                if "МиБ" in doc:
                    size = int(re.search(r"(\d+) МиБ", question)[1])
                    assert re.search(rf"лимит[^\d]*{value} МиБ\b", answer, re.I) and re.search(rf"\b{size} МиБ\b", answer)
                    assert answer.startswith("Да." if size<=value else "Нет.")
                    if size>value:
                        assert f"на {size-value} МиБ" in answer
                elif "Retry-After" in doc:
                    delay = re.search(r"Retry-After:\s*(\d+)",question)[1]
                    assert re.search(rf"\b{value} запросов в минуту", answer) and f"не менее {delay} секунд" in answer
                elif "корзин" in doc.lower():
                    days = int(re.search(r"(\d+) дней назад",question)[1])
                    assert days < value and re.search(rf"\b{value} дней", answer) and "вручную" in answer
                else:
                    assert "версий" in doc and re.search(rf"\b{value} версий", answer) and "срок в днях не задан" in answer
        counts[actual["config"]] += 1
    print("Cited answers checked against retrieved text and policy values:", dict(counts))
    return counts


def submission_files(out):
    """Check the frozen measurements even when GitHub's ZIP has no Git index."""
    if out.name == "hw3-support" and (out / "repro/state.json").is_file():
        digest = hashlib.sha256()
        entries = sorted(p for p in out.rglob("*") if p.is_file())
        for path in entries:
            digest.update(path.relative_to(out).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
        assert digest.hexdigest() == "53aede86f30f269f31d3fc70cd0956650a6a59fc14f2d7811d90d83d787c412c", "The published measurements have changed"
        print("PASS", len(entries), "evidence files checked by SHA-256")

    if Path(".git").exists():
        return set(subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0"))
    print("Source archive. Checking the extracted files without a Git index.")
    folders = [out, *(Path(d) for d in (".github", "bench", "config", "data", "nimbus",
                                        "ops", "reports", "tests", "tools"))]
    files = {p.name for p in Path(".").iterdir() if p.is_file() and p.name not in (".env", ".env.contract")}
    files.update(p.as_posix() for folder in folders for p in folder.rglob("*")
                 if p.is_file() and "__pycache__" not in p.parts)
    return files


def audit(out,final=True):
    if not __debug__:raise RuntimeError("Run the verifier without -O")
    official=lines("data/cases_eval.jsonl")
    own=read(out/"eval/custom.json")
    cases={c["case_id"]:c for c in official+own}
    assert len(official)==24 and len(own)==12 and len(cases)==36
    expected={f"{v}/{c}/{i}" for v,c,i in itertools.product(["baseline","candidate"],cases,[1,2])}
    attempts=lines(out/"eval/attempts.jsonl")
    steps=lines(out/"eval/steps.jsonl")
    reviews=lines(out/"eval/reviews.jsonl")
    assert len(attempts)==len(reviews)==len(expected)==144
    assert {a['attempt'] for a in attempts}=={a['attempt'] for a in reviews}==expected
    assert len({a["space"] for a in attempts})==144
    assert all(a["end"]>=a["start"] and a["clock"]=="perf_counter" for a in attempts)
    assert all(c["ended"]>=c["sent"] for r in steps for c in conversations(r["actual"]))
    expected_steps={(a,i) for a in expected for i in range(len(cases[a.split('/')[1]]['steps']))}
    assert len(steps)==len(expected_steps) and {(s["attempt"],s["index"]) for s in steps}==expected_steps
    assert len([s for s in steps if "/eval-" in s["attempt"]])==160
    assert Counter(a['split'] for a in attempts)==dict(eval=96,own=48)
    requests={}
    for s in steps:
        a=s["attempt"]
        step=cases[a.split('/')[1]]["steps"][s["index"]]
        assert s["step"]==step and "actual" in s
        if s['actual'].get("state")=="failed":assert s["actual"].get("error")
        for t in traces(s["actual"]):
            rid=t["request_id"]
            if rid in requests:
                assert step["operation"]=="repeat_confirmation" and requests[rid]==t
            requests[rid]=t
            assert t["config"]==a.split('/')[0] and t["mode"]=="real"
            if t["operation"]=="message":
                if t["guardrail_decision"]=="allow":
                    assert t["calls"] and all(c["params"]["model"]=="nimbus-local" for c in t["calls"])
                else:
                    assert not t["calls"] and not t["tools"] and not t["search"]
            assert t["state"]!="running"
    assert len(set(t["trace_id"] for t in requests.values()))==len(requests)
    print("PASS 96 eval + 48 own,",len(steps),"steps, 160 official,",len(requests),"unique evaluation requests")
    judges=lines(out/"eval/judge.jsonl")
    required={(s["attempt"],s["index"]) for s in steps if s["step"]["operation"]=="message"}
    assert len(judges)==len(required) and {(j['attempt'],j['index']) for j in judges}==required
    raw_inputs={(r["attempt"],r["index"]):prompt(r) for r in steps if r["step"]["operation"]=="message"}
    for j in judges:
        assert raw_inputs[j["attempt"],j["index"]]==j["input"]
        assert j["input_hash"]==hashlib.sha256(js(j["input"]).encode()).hexdigest()
    assert js(score(out))==js(reviews),"inconsistent decisions"
    from .audit import review,mechanical
    sensitivity = review(out)
    counts = mechanical(out)
    if final:
        assert not sensitivity["changed_outcomes"] and sensitivity["choice"] == sensitivity["original"]
        # A surplus flag for an empty requirement list must never add a fact.
        # Check the raw verdict, the scored message and the independent review sample.
        split = [r for r in sensitivity["affected"] if r["given"]]
        assert all(r["mode"] == "all parts" and len(r["given"]) == 1 for r in split)
        surplus = [r for r in sensitivity["affected"] if not r["given"]]
        reviewed = {(r["attempt"], m["index"]): m for r in reviews for m in r["messages"]}
        raw = {(j["attempt"], j["index"]): j for j in judges}
        sample = lines(out/"eval/human-sample.jsonl")
        for r in surplus:
            key = (r["attempt"], r["index"])
            vote = raw[key]
            assert vote["input"]["required_facts"] == [] and vote["verdict"]["facts"] == r["marks"]
            assert reviewed[key]["facts"] == []
            assert any(q["input"] == vote["input"] and q["checks"]["split_fact"] for q in sample)
        assert counts["terminal_vs_history"] == sum(t["operation"] == "message" for t in requests.values())
        print("Split facts:", len(split), "Surplus flags for human review:", len(surplus), "Checks:", counts)
    recomputed=quality(out)
    assert recomputed==read(out/"eval/summary.json")
    assert len(lines(out/"eval/human-sample.jsonl"))>=12
    print("PASS",len(judges),"machine judgments, reproducible scores. Human check remains separate.")
    loads=lines(out/"load/requests.jsonl")
    assert len(loads)==90 and {(r["level"],r["idx"]) for r in loads}==set(itertools.product([1,4,8],range(30)))
    assert all(not x['warmup'] and x['config']==recomputed['decision']['choice'] for x in loads)
    assert len({r.get("request_id") or (r["level"],r["idx"]) for r in loads})==90
    assert not ({x.get("request_id") for x in loads}&set(requests))
    assert all(x.get('state') in ('done','cancelled','error','failed') for x in loads)
    assert len(lines(out/"load/warmup.jsonl"))==9
    assert all(x["warmup"] for x in lines(out/"load/warmup.jsonl"))
    runs=lines(out/"load/runs.jsonl")
    assert len(runs)==3 and {r["level"] for r in runs}=={1,4,8}
    for r in runs:
        observed=sorted((x for x in loads if x["level"]==r["level"]), key=lambda x:x["idx"])
        assert [x["question"] for x in observed]==r["mix"]
        assert all(r["start"]<=x["sent"]<=x["ended"]<=r["end"] for x in observed)
    assert all(r["actors"]==8 and r["mix"]==runs[0]["mix"] for r in runs)
    for level in (1,4,8):
        batch=[r for r in loads if r["level"]==level]
        assert len({(x["space"],x["user"]) for x in batch})==8
    profile = series(out, "load/burst.json",
                     {k: f"burst/{k}.jsonl" for k in ("runs", "warmup", "requests", "engine")})
    burst = profile["requests"]
    assert len(burst)==30 and len(profile["warmup"])==3
    assert len(profile["runs"]) == 1 and profile["runs"][0]["mix"] == runs[0]["mix"]
    assert profile["engine"] and all(r["warmup"] for r in profile["warmup"])
    assert len({(x["space"],x["user"]) for x in burst})==4
    assert [r["question"] for r in sorted(burst,key=lambda x:x["idx"])]==runs[0]["mix"]
    assert all(r["level"]==8 and r["config"]==recomputed["decision"]["choice"] for r in burst)
    denials=[r for r in burst if r["status"]==429]
    assert all(r["state"]=="error" and r["retry_after"] and not r.get("trace") and r["first_ms"] is None for r in denials)
    print("PASS 30 burst outcomes,",len(denials),"HTTP 429 recorded")
    load=load_stats(out)
    assert load==read(out/"load/summary.json") and all(v["overlap"]==int(k) for k,v in load.items())
    print("PASS 90 outcomes, 9 warm-ups, measured overlap 1/4/8 and raw percentiles")
    for kind in ("direct","combined","retry","cancel"):
        r=read(out/f"traces/{kind}.json")
        t=r["trace"]
        assert r['attempt'] in expected and requests[t["request_id"]]==t
        assert r["phoenix_spans"] and all(x['attributes']['request_id']==t['request_id'] and x['context']['trace_id']==t["trace_id"] for x in r["phoenix_spans"])
    assert [op["name"] for op in read(out/"traces/combined.json")["trace"]["tools"]]==["get_account","get_service_status"]
    assert read(out/"traces/retry.json")["trace"]["retries"]==1
    assert read(out/"traces/cancel.json")["trace"]["state"]=="cancelled"
    print("PASS 4 Phoenix exports matched by trace and request identifiers")
    roll=lines(out/"release/rollback.jsonl")
    assert [r["request"]["config"] for r in roll]==["baseline","candidate","baseline"]
    assert len({r['request']['chat'] for r in roll})==1 and [len(r['snapshot']['history']) for r in roll]==[1,2,3]
    assert len({r["snapshot"]["memory"][0]["id"] for r in roll})==1
    probes = series(out, "rag/index.json", {
        f"{k}-{v}": f"rag/{k}-{v}.json"
        for v in ("baseline", "candidate") for k in ("reindex", "access")
    })
    for v in ("baseline","candidate"):
        assert all(probes[f"reindex-{v}"]["checks"].values())
        for entry in probes[f"access-{v}"].values():
            assert entry["expected"]==sorted(x["document_id"] for x in entry["log"][0]["ranked"])
    audit_sources(out)
    print("PASS manifest fingerprints, retrieval, isolation and rollback")
    if final:
        assert recomputed["decision"]["provisional"] and recomputed["decision"]["choice"] in ("baseline","candidate")
        audit_requests(requests,loads)
        audit_cited_answers(steps)
        audit_release(out, sensitivity)
        from .report import tables, human_table
        report=Path("reports/REPORT.md").read_text(encoding="utf-8")
        for table in tables(recomputed,load):assert table in report,"report differs from raw data"
        included = submission_files(out)
        if out.name == "hw3-support":
            path = Path("reports/human-reviews.json")
            assert path.as_posix() in included
            sample = lines(out/"eval/human-sample.jsonl")
            table = human_table(sample, read(path))
            assert table in report, "Human assessments differ from report"
            print("Review coverage", table.splitlines()[0])
        assert f'{counts["exact_input_vs_provider"]} точных подсчётов' in report
        assert f'{len(sensitivity["affected"])} несовпадений' in report
        for p in [Path(x) for x in ("README.md","reports/DEMO.md","reports/REPORT.md","reports/experiment.md")]:
            for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)",p.read_text(encoding="utf-8")):
                if link.startswith(("https://","http://","#")):continue
                q=p.parent/unquote(link.split('#')[0])
                assert q.exists(),(str(p),link)
                assert q.resolve().is_relative_to(Path.cwd().resolve()),(str(p),link)
                name=q.resolve().relative_to(Path.cwd().resolve()).as_posix()
                if q.is_dir():
                    assert any(path.startswith(name+"/") for path in included), (str(p),link)
                else:
                    assert name in included, (str(p),link)
        for p in out.rglob("*"):
            if not p.is_file() or "checkpoints" in p.parts:continue
            if p.relative_to(out).parts[0] in ("metrics","tools","memory","dev"):continue
            if p.name=="review.html":continue
            assert p.as_posix() in included,p
        for name in ("eval/steps.jsonl","eval/attempts.jsonl","eval/reviews.jsonl","load/requests.jsonl","eval/judge.jsonl",
                     "release/rollback.jsonl","tests/junit.xml","traces/retry.json","manifest.json"):
            assert (out/name).as_posix() in included,name
        for p in included:
            if not p:continue
            assert not p.endswith((".safetensors",".onnx",".gguf",".env",".env.contract")) and not p.startswith(".local/")
            if p.startswith((out.as_posix()+"/","reports/")):
                content=Path(p).read_text(encoding="utf-8")
                assert not re.search(r"(?i)(?:[A-Z]:[\\/]+Users[\\/]|/mnt/[a-z]/Users/|Bearer [a-z0-9._-]{20,}|(?:PG_ADMIN|TOKEN_ALICE)=[a-z0-9]{20,})",content),p
        print("PASS persistence, report tables, links, included evidence and export hygiene")
    return True
if __name__=="__main__":audit(Path("artifacts")/sys.argv[1],"--partial" not in sys.argv)
