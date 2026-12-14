import httpx,time,sys,os
for _ in range(150):
    try:
        r=httpx.get("http://127.0.0.1:8080/health",timeout=8)
        r.raise_for_status()
        data=r.json()
        if all(data.get(k) for k in ("llm","db","pgvector","desk","index","phoenix","agent")):
            print(data)
            break
        print(data)
    except Exception as e: print(type(e).__name__)
    time.sleep(2)
else: sys.exit("not ready")
