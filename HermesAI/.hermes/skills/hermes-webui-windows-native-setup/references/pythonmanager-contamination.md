# pythonmanager-contamination.md

Session date: 2026-06-02

Context: Windows 10 machine with Python 3.11 from uv and a separate Python 3.14 install.

Symptoms: running arbitrary Python commands raised

```
AssertionError: SRE module mismatch
  File "...uv/python/cpython-3.11-windows-x86_64-none/Lib\re\_compiler.py", line 18, in <module>
    assert _sre.MAGIC == MAGIC, "SRE module mismatch"
```

Cause: the shell's `PYTHONHOME` pointed at the uv-managed Python 3.11 Lib directory.
Even when invoking `python.exe` from Python 3.14, CPython honored the contaminated
`PYTHONHOME` and imported a mismatched stdlib.

Fix:

```bash
env -u PYTHONHOME -u PYTHONPATH "<python>" ...
```

Why it matters: this made the previously recommended `bootstrap.py` path unusable,
because the repo WebUI setup path creates/uses `.venv/Scripts/python.exe`,
and that Python interpreter also inherits the contaminated env unless explicitly
unset. The Docker bootstrap failed separately with:

```
exec /hermeswebui_init.bash: no such file or directory
```

so the working native Windows flow is manual: create a clean venv, install
requirements, run `server.py` directly.
