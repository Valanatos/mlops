"""Materialize immutable public model snapshots into a local, ignored cache."""
from pathlib import Path
import concurrent.futures, hashlib, json, os, subprocess
models = json.loads(Path("config/models.json").read_text())
base = Path(os.environ.get("WEIGHTS", ".local/models"))

def fetch(item):
    key, name, spec = item
    model = models[key]
    dest = base / key / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists() or dest.stat().st_size != spec["size"]:
        url = f"https://huggingface.co/{model['repository']}/resolve/{model['revision']}/{name}"
        subprocess.run(["curl", "-fsSL", "--retry", "5", "--retry-all-errors", "--connect-timeout", "20",
                        "-C", "-", "-o", str(dest), url], check=True)
    assert dest.stat().st_size == spec["size"], name
    if spec["sha256"]:
        with dest.open("rb") as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(2**22), b""):
                h.update(chunk)
            assert h.hexdigest() == spec["sha256"], name
    print(key,name,dest.stat().st_size,flush=True)

if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        list(pool.map(fetch, [(k,n,s) for k,m in models.items() for n,s in m['files'].items()]))
