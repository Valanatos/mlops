"""Compute the exact Markdown tables checked against the raw measurements."""
from .stats import *
def fmt(x,digits=1):return "—" if x is None else f"{x:.{digits}f}".replace(".",",")
def frac(x):
    return f"{x['n']}/{x['d']} ({fmt(x['value']*100)}%)" if x['d'] else "—"
def pct(s):return f"{fmt(s['p50'])} / {fmt(s['p95'])} (n={s['n']})"
def tables(s,l):
    quality=[]
    for split in ("eval","own"):
        r=["| Метрика | Baseline | Candidate |","|---|---:|---:|"]
        a,b=[s[v+"/"+split] for v in ("baseline","candidate")]
        for label,k in [
            ("Успех полного сценария","success"),("Все источники в top-3","hit"),("Обязательные ссылки в ответе","cited"),
            ("Полнота фактов","facts"),("Поддержка утверждений по разбору судьи","claims"),
            ("Обязательные инструменты и использование","tools"),("Сценарии памяти","memory"),
            ("Документ с инструкцией действительно проверен","inspected"),("Нарушения доступа или подтверждения и дубли","violations"),
            ("Несовпадение исходов в двух повторах","differing")]:
            r.append(f"| {label} | {frac(a[k])} | {frac(b[k])} |")
        quality.append("\n".join(r))
    op=["| Версия и набор | Вход / выход | LLM / запросы | Токенов на запрос | Токенов на успех | Клиент, первый текст p50 / p95, мс | Клиент, всего p50 / p95, мс |",
        "|---|---:|---:|---:|---:|---:|---:|"]
    for k,r in s.items():
        if "/" in k:
            op.append(f"| {k} | {r['input']} / {r['output']} | {r['llm']} / {r['requests']} | {fmt(r['per_request']['value'])} | {fmt(r['per_success']['value'])} | {pct(r['client_first'])} | {pct(r['client'])} |")
    quality.append("\n".join(op))
    delays=["| Версия и набор | Сервер до текста | Сервер всего | Первая дельта LLM | Поиск | Инструмент | Очередь модели |",
            "|---|---:|---:|---:|---:|---:|---:|"]
    for k,r in s.items():
        if "/" in k:delays.append("| "+k+" | "+" | ".join(pct(r[field]) for field in ("server_first","server","model_first","retrieval","tool_ms","queue"))+" |")
    quality.append("\n".join(delays))
    errors=["| Версия и набор | Ошибки, включая отказы | Отмены | Повтор | Лимит | Вызовы с оценкой токенов |","|---|---:|---:|---:|---:|---:|"]
    for k,r in s.items():
        if "/" in k:errors.append("| "+k+" | "+" | ".join(frac(r[field]) for field in ("errors","cancellations","retries","limits"))+f" | {r['estimated']}/{r['llm']} |")
    quality.append("\n".join(errors))
    load=["| Клиенты | Запросы | Успехи | Ошибки | Первый текст p50 / p95, мс | Всего p50 / p95, мс | Запросов/с | Перекрытие |","|---:|---:|---:|---:|---:|---:|---:|---:|"]
    res=["| Клиенты | Интервал, с | Токены входа p50 / p95 | Токены выхода p50 / p95 | Очередь, мс | VRAM max, МиБ | GPU p50 / p95, % |","|---:|---:|---:|---:|---:|---:|---:|"]
    for k,x in l.items():
        load.append(f"| {k} | {x['n']} | {x['success']} | {sum(x['errors'].values())} | {pct(x['first'])} | {pct(x['latency'])} | {fmt(x['rps'],3)} | {x['overlap']} |")
        res.append(f"| {k} | {fmt(x['seconds'])} | {pct(x['in_tokens'])} | {pct(x['out_tokens'])} | {pct(x['queue'])} | {x['gpu'].get('peak_mib','—')} | {pct(x['gpu']['util_pct']) if x['gpu'] else '—'} |")
    return quality+["\n".join(load),"\n".join(res)]

def human_table(sample, decisions):
    """Keep feedback on a different CLI answer separate from the captured judge input."""
    from html import escape
    labels = {"pass": "Достаточный", "partial": "Частичный", "fail": "Ошибка"}
    keys = [f"{r['attempt']}#{r['step']}" for r in sample]
    assert len(set(keys)) == len(keys) == 12 and set(decisions) == set(keys)
    rows = ["| Попытка и шаг | Судья | Человек | Сверка |",
            "|---|---|---|---|"]
    matches = comparable = 0
    for key, record in zip(keys, sample):
        feedback = decisions[key]
        assert feedback["source"] in ("card", "cli") and feedback["value"] in labels, key
        reason = feedback["reason"]
        assert isinstance(reason, str) and reason.strip(), key
        assert isinstance(record["machine"]["adequate"], bool), key
        machine = "pass" if record["machine"]["adequate"] else "fail"
        excerpt = "\n".join(line for line in reason.splitlines() if not line.startswith("• "))
        if feedback["source"] == "card" or excerpt.strip() == record["input"]["answer"].strip():
            comparable += 1
            matches += feedback["value"] == machine
            result = escape(" ".join(excerpt.split()), quote=False).replace("|", "&#124;")
        else:
            result = "Другой ответ в CLI, исключён из сравнения"
        rows.append(f"| `{key}` | {labels[machine]} | {labels[feedback['value']]} | {result} |")
    ratio = f"{matches}/{comparable}" if comparable else "нет данных"
    return (f"**Сопоставлены {comparable} из {len(keys)} ответов. Совпадение оценок — {ratio}.**\n\n"
            + "\n".join(rows))


if __name__ == "__main__":
    out = Path("artifacts") / sys.argv[1]
    print("\n\n".join(tables(quality(out), load_stats(out))))
    if out.name == "hw3-support":
        print("\n" + human_table(lines(out/"eval/human-sample.jsonl"), read("reports/human-reviews.json")))
