from pathlib import Path
import secrets, os, sys
p=Path(sys.argv[1] if len(sys.argv)>1 else ".env")
text=p.read_text() if p.exists() else Path(".env.example").read_text()
if not p.exists() or any(l.endswith('=') for l in text.splitlines()):
    with p.open('w') as f:
        for line in text.splitlines():
            if line.endswith('='):
                line+=secrets.token_hex(24)
            print(line,file=f)
    p.chmod(0o600)
