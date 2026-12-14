"""Start load recording from the same directory as Make. Collect Windows GPU readings."""
import os,subprocess,threading,shutil,time
from pathlib import Path
level=os.environ["CONCURRENCY"]
out=Path("artifacts")/os.environ["RUN_ID"]/"load"
out.mkdir(exist_ok=True,parents=True)
dest=out/f"gpu-{level}.csv"
stop=threading.Event()
exe=shutil.which("nvidia-smi.exe") or shutil.which("nvidia-smi")
def collect():
    if not exe:return
    while not stop.is_set():
        t=time.monotonic()
        r=subprocess.run([exe,"--query-gpu=timestamp,memory.used,memory.free,utilization.gpu,power.draw",
                              "--format=csv"],capture_output=True,text=True,timeout=5)
        if r.returncode==0:
            with dest.open("a") as f:
                if not f.tell():f.write(r.stdout.splitlines()[0]+"\n")
                f.write(r.stdout.splitlines()[1]+"\n")
        stop.wait(max(.01,1-(time.monotonic()-t)))
thread=threading.Thread(target=collect)
thread.start()
try:
    result=subprocess.run(["bash","ops/compose.sh","run","--rm","--no-deps","-T","--user",f"{os.getuid()}:{os.getgid()}","runner","python","-m","bench.run","load"])
    raise SystemExit(result.returncode)
finally:
    stop.set()
    thread.join()
