import os
import pty
import select
import subprocess
import sys
import termios

from ops.cli import commands


def test_single_command():
    assert list(commands("/history")) == ["/history"]


def test_invalid_input(monkeypatch, capsys):
    lines = iter(["работ\udcd0ает", "/remember test \udcd0", "привет"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(lines))
    assert next(commands(None)) == "привет"
    assert capsys.readouterr().out.count("не отправлено") == 2


def test_backspace_cyrillic():
    """Reproduce a WSL terminal where the kernel erases only one byte."""
    master, slave = pty.openpty()
    try:
        attrs = termios.tcgetattr(slave)
        attrs[0] &= ~getattr(termios, "IUTF8", 0x4000)  # Linux IUTF8
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        code = "from ops.cli import commands; print('RESULT', next(commands(None)))"
        with subprocess.Popen([sys.executable, "-c", code], stdin=slave, stdout=slave,
                              stderr=slave, env={**os.environ, "TERM":"dumb"}) as proc:
            output = b""
            try:
                while b"> " not in output:
                    assert select.select([master], [], [], 5)[0], output
                    output += os.read(master, 4096)
                os.write(master, "работя\x7fает я\x7fли?\n".encode())
                assert proc.wait(timeout=5) == 0
                while select.select([master], [], [], 0)[0]:
                    output += os.read(master, 4096)
                assert "RESULT работает ли?".encode() in output, output
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(slave)
        os.close(master)
