# Linis

*Linis* (Filipino: "clean") — a local, safety-first cleanup tool for a Windows developer laptop.
See [PRD.md](PRD.md) for the full requirements.

## Setup (development)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

## Try it safely on fake files

```powershell
.\.venv\Scripts\python scripts\make_sandbox.py          # creates %USERPROFILE%\LinisSandbox
.\.venv\Scripts\linis --sandbox "$HOME\LinisSandbox" info
```
