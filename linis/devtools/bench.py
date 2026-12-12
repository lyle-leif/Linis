"""Read-only timing of the slow spots (v1.2.1). Changes nothing.

    python -m linis.devtools.bench [--ai] [--storage]

``--ai`` also asks the local model a question; ``--storage`` also walks the whole drive.
"""

from __future__ import annotations

import subprocess
import sys
import time


def timed(label: str, fn) -> None:
    start = time.perf_counter()
    try:
        extra = fn() or ""
    except Exception as e:  # noqa: BLE001 - one failing probe must not stop the rest
        extra = f"failed: {type(e).__name__}: {e}"
    print(f"{label:34s} {1000 * (time.perf_counter() - start):9.0f} ms  {extra}", flush=True)


def _cli(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "linis.cli.entry", *args], capture_output=True, timeout=120, check=False)


def main(argv: list[str]) -> int:
    timed("linis --version (new process)", lambda: _cli("--version"))

    from linis.core import actions, apps, db, dev_caches, hidden_files, temp_clean
    from linis.core.config import make_context
    from linis.gui.api import Api

    ctx = make_context(None)
    conn = db.open_db(ctx)
    timed("developer caches (measure)", lambda: f"{len(dev_caches.find(ctx))} tools")
    if hasattr(dev_caches, "load"):
        timed("developer caches (saved)", lambda: "ok" if dev_caches.load(ctx) else "nothing saved")
    api = Api(ctx)
    try:
        timed("app Overview, first call", lambda: api.overview().get("error"))
        timed("app Overview, again", lambda: api.overview().get("error"))
    finally:
        api.close()
    timed("temp summary", lambda: temp_clean.summary(ctx)["from"])
    timed("hidden files lookup", lambda: f"{len(hidden_files.find(ctx))} rows")
    timed("chat: greeting (route)", lambda: "local" if actions.route(ctx, conn, "hello") else "goes to the AI")
    timed("chat: matched command", lambda: "routed" if actions.route(ctx, conn, "turn off hibernation") else "not routed")
    timed("apps scan", lambda: f"{len(apps.build_report(ctx).apps)} apps")
    if "--storage" in argv:
        from linis.core import storage

        timed("storage scan", lambda: f"{storage.build_report(ctx).errors} errors")
    if "--ai" in argv:
        from linis.core.agent import Agent

        def first_token() -> str:
            agent = Agent(ctx, conn)
            start = time.perf_counter()
            seen: list[float] = []
            agent.ask("how does a computer use memory?",
                      on_token=lambda t: seen.append(time.perf_counter() - start))
            return f"first token {1000 * seen[0]:.0f} ms" if seen else "no tokens"

        timed("chat: AI answer (whole)", first_token)
        timed("ollama ps", lambda: " | ".join(subprocess.run(
            ["ollama", "ps"], capture_output=True, text=True, timeout=20, check=False).stdout.split("\n")[1:3]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
