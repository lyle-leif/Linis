"""Changes to Windows' big hidden files, through Windows' own commands only (PRD S26).

Two halves:

* ``run(ctx, key, action, options)`` — the normal (not admin) side. Checks the request
  against ``hidden_files`` (key + action id + option names only, never a path), opens
  Windows pages / shuts WSL down directly, and for admin actions writes a job file and
  starts ``Linis.exe --system-helper <job>`` through the Windows admin prompt.
* ``main([job])`` — the admin helper. It trusts nothing in the job: the action must be in
  the allow-list, the disk image is looked up AGAIN by its key (the job never carries a
  path), every check runs again, and only fixed argv lists run (no shell).

Long commands (DISM, diskpart) are never ended on a timeout: the helper keeps writing
``<job>.progress.json`` ("still running") and the caller keeps checking (fix 3). The
laptop is kept awake while the helper works (fix 4). diskpart always gets a separate
"select + detach" script when anything fails, and success means the disk is detached and
its size was measured before and after; diskpart's text is shown, never parsed (fix 1).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import audit, db
from .config import Context, make_context
from .hidden_files import (ADMIN_ACTIONS, OPENERS, SMALL_GAIN, Env, compact_commands, default_env, find,
                           hibernate_commands, hibernate_state, preflight, validate, vhdx_for, vhdx_in_use)
from .summarize import size_text

DECLINED = 1223
TAIL = 1500
STILL_RUNNING_AFTER = 30          # seconds before the UI says "still running"
PRUNE_DAYS = 30
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

Runner = Callable[[list[str], Callable[[float], None]], tuple[int, str]]

LABELS = {"hibernate_off": "Hibernation turned off", "hibernate_reduced": "Hibernation file made smaller",
          "hibernate_on": "Hibernation turned on", "compact_vhdx": "Disk image compacted",
          "component_cleanup": "Windows components cleaned up", "reserved_off": "Reserved storage turned off",
          "reserved_on": "Reserved storage turned on", "measure_restore_points": "Restore points measured",
          "clear_delivery_opt": "Delivery Optimization cache cleared"}


# ------------------------------------------------------------------ files
def jobs_dir(ctx: Context) -> Path:
    from . import force_remove

    return force_remove.jobs_dir(ctx)


def paths(job: Path) -> dict[str, Path]:
    stem = job.with_suffix("")
    return {"result": Path(f"{stem}.result.json"), "progress": Path(f"{stem}.progress.json"),
            "script": Path(f"{stem}.diskpart.txt"), "detach": Path(f"{stem}.detach.txt")}


def prune(ctx: Context, *, now: float | None = None) -> int:
    """Fix 10: result files older than 30 days go."""
    now = time.time() if now is None else now
    n = 0
    for f in jobs_dir(ctx).glob("system-*.result.json") if jobs_dir(ctx).is_dir() else []:
        try:
            if now - f.stat().st_mtime > PRUNE_DAYS * 86400:
                f.unlink()
                n += 1
        except OSError:
            continue
    return n


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def read_progress(job: Path) -> dict | None:
    try:
        return json.loads(paths(job)["progress"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ running commands (never killed)
def _real_runner(argv: list[str], tick: Callable[[float], None]) -> tuple[int, str]:
    """Run without a timeout. ``tick(elapsed)`` every second while it runs."""
    t0 = time.time()
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
    except OSError as e:
        return 1, str(e)
    chunks: list[bytes] = []

    def reader():
        for line in iter(p.stdout.readline, b""):
            chunks.append(line)
            if len(chunks) > 400:
                del chunks[:200]
    th = threading.Thread(target=reader, daemon=True)
    th.start()
    while p.poll() is None:
        tick(time.time() - t0)
        time.sleep(1)
    th.join(timeout=5)
    from .hidden_files import decode

    return p.returncode, decode(b"".join(chunks))


def sandbox_runner(log: list | None = None) -> Runner:
    """Never runs anything: records the argv and answers 0."""
    def run(argv, tick):
        if log is not None:
            log.append(list(argv))
        tick(0.0)
        return 0, "(sandbox: not run) " + subprocess.list2cmdline(argv)
    return run


def _keep_awake(on: bool) -> None:
    """Fix 4: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) while working."""
    if os.name != "nt":
        return
    import ctypes

    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


# ------------------------------------------------------------------ the work (runs in the admin helper)
def _safe_vhdx_path(p: str) -> str | None:
    """Why ``p`` can't go into a diskpart script, else None."""
    if any(c in p for c in '"\r\n') or not p.lower().endswith(".vhdx"):
        return "the disk image path has characters Linis won't put in a diskpart script"
    try:
        st = os.lstat(p)
    except OSError:
        return "the disk image is gone"
    if getattr(st, "st_file_attributes", 0) & 0x400:          # FILE_ATTRIBUTE_REPARSE_POINT
        return "the disk image is a link — never followed"
    return None


def execute(ctx: Context, env: Env, key: str, action: str, options: dict | None = None, *,
            runner: Runner, progress: Callable[[dict], None] | None = None) -> dict:
    options = {k: bool(v) for k, v in (options or {}).items()}
    t0 = time.time()
    phase = {"phase": "checking"}

    def report(**kw):
        phase.update(kw)
        if progress:
            el = time.time() - t0
            progress({**phase, "elapsed": round(el, 1), "still_running": el > STILL_RUNNING_AFTER})

    def tick_for(name):
        return lambda el: report(phase=name)

    out = {"ok": False, "message": "", "size_before": None, "size_after": None, "freed": 0,
           "free_after": None, "output_tail": "", "action": action, "key": key}
    pf = preflight(env, action)
    if pf["block"]:
        out["message"] = pf["block"]
        return out
    try:
        row, act = validate(find(ctx, env), key, action, options)
    except ValueError as e:
        out["message"] = f"Refused: {e}"
        return out
    if action not in ADMIN_ACTIONS:
        out["message"] = "Refused: not an admin action."
        return out
    free_before = env.free()
    log: list[str] = []

    def run(argv: list[str], name: str) -> int:
        report(phase=name)
        code, text = runner(argv, tick_for(name))
        log.append(f"> {subprocess.list2cmdline(argv)}\n{text.strip()}")
        audit.log(ctx, "system_cmd", op=action, key=key, argv=argv, code=code, output_tail=text[-400:])
        return code

    ok = True
    if action.startswith("hibernate_"):
        state = hibernate_state(env)
        size_before = env.root_sizes().get("hiberfil.sys") or 0
        out["size_before"] = size_before
        for argv in hibernate_commands(state, action):
            if run(argv, "powercfg") != 0:
                ok = False
                break
        out["size_after"] = env.root_sizes().get("hiberfil.sys") or 0
    elif action == "compact_vhdx":
        v = vhdx_for(env, key)
        why = _safe_vhdx_path(v.path) if v else "the disk image isn't found any more"
        if why:
            out["message"] = f"Refused: {why}"
            return out
        if options.get("trim") and v.distro and not v.docker:
            run(["wsl", "-d", v.distro, "-u", "root", "fstrim", "-av"], "trimming inside Linux")
            run(["wsl", "--shutdown"], "shutting WSL down")
            for _ in range(30):                      # the VM lets go of the disk after a few seconds
                if not env.held(v.path):
                    break
                time.sleep(1)
        busy = vhdx_in_use(env, v)                   # fix 2: checked again right before attach
        if busy:
            out["message"] = f"Not compacted: {busy}."
            return out
        size_before = env.size_of(v.path)
        out["size_before"] = size_before
        files = paths(Path(ctx.data_dir) / "jobs" / f"system-{os.getpid()}-{int(t0)}.json")
        script, detach = files["script"], files["detach"]
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(f'select vdisk file="{v.path}"\nattach vdisk readonly\ncompact vdisk\ndetach vdisk\n',
                          encoding="utf-8")
        try:
            code = run(["diskpart", "/s", str(script)], "compacting (can't be stopped)")
            if code != 0:
                ok = False
                detach.write_text(f'select vdisk file="{v.path}"\ndetach vdisk\n', encoding="utf-8")
                run(["diskpart", "/s", str(detach)], "detaching the disk")
        finally:
            for f in (script, detach):
                try:
                    f.unlink()
                except OSError:
                    pass
        detached = not env.held(v.path)
        size_after = env.size_of(v.path)
        out["size_after"] = size_after
        ok = ok and detached and size_before is not None and size_after is not None
        if not detached:
            out["message"] = "The disk may still be attached: restart the laptop before starting WSL/Docker."
        if ok and options.get("sparse") and v.distro and not v.docker:
            run(["wsl", "--manage", v.distro, "--set-sparse", "true"], "turning on auto-shrink")
    elif action == "component_cleanup":
        ok = run(["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup"],
                 "cleaning up Windows components (can't be stopped)") == 0
    elif action in ("reserved_off", "reserved_on"):
        run(["dism.exe", "/Online", "/Get-ReservedStorageState"], "checking reserved storage")
        state = "Disabled" if action == "reserved_off" else "Enabled"
        ok = run(["dism.exe", "/Online", "/Set-ReservedStorageState", f"/State:{state}"],
                 "changing reserved storage") == 0
    elif action == "measure_restore_points":
        ok = run(["vssadmin", "list", "shadowstorage"], "measuring restore points") == 0
    elif action == "clear_delivery_opt":
        ok = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                  "Delete-DeliveryOptimizationCache -Force"], "clearing Delivery Optimization") == 0

    out["free_after"] = env.free()
    out["freed"] = max(0, out["free_after"] - free_before)
    out["output_tail"] = "\n\n".join(log)[-TAIL:]
    out["ok"] = ok
    if not out["message"]:
        out["message"] = _message(action, ok, out)
    report(phase="done")
    return out


def _message(action: str, ok: bool, r: dict) -> str:
    if not ok:
        return "Windows reported a problem — see the output below. Nothing else was changed."
    if action == "measure_restore_points":
        return "Measured — see the output below (Windows' own wording)."
    freed = r["freed"]
    if action == "compact_vhdx":
        before, after = r["size_before"] or 0, r["size_after"] or 0
        gain = max(0, before - after)
        if gain < SMALL_GAIN:
            return (f"Compacted, but under 100 MB was freed ({size_text(gain)}). "
                    "Delete files inside Linux/Docker first, or use Trim first.")
        return f"Compacted: {size_text(before)} → {size_text(after)}. Freed {size_text(gain)}."
    head = LABELS.get(action, "Done") + "."
    if freed > 0:
        head += f" Freed {size_text(freed)} (C: now {size_text(r['free_after'])} free)."
    return head


# ------------------------------------------------------------------ the admin helper process
def check_job(ctx: Context, job_file: Path, job: dict) -> None:
    from . import force_remove

    if not force_remove._inside(str(job_file), str(jobs_dir(ctx))):
        raise ValueError("The job file is not in Linis's own jobs folder.")
    if not isinstance(job, dict) or job.get("kind") != "system" or job.get("version") != 1:
        raise ValueError("The job file is not a Linis system job.")
    if bool(job.get("sandbox")) != bool(ctx.sandbox):
        raise ValueError("The job file was made for another Linis setup.")
    if job.get("action") not in ADMIN_ACTIONS or not isinstance(job.get("key"), str):
        raise ValueError("Unknown action.")
    if not isinstance(job.get("options", {}), dict):
        raise ValueError("Bad options.")


def main(argv: list[str] | None = None, *, ctx: Context | None = None, env: Env | None = None,
         runner: Runner | None = None, awake: Callable[[bool], None] = _keep_awake) -> int:
    """Exit codes: 0 done (see the result file), 2 refused, 3 bad arguments."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        return 3
    job_file = Path(argv[0])
    try:
        job = json.loads(job_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 3
    ctx = ctx or make_context(job.get("sandbox") or None)
    files = paths(job_file)
    try:
        check_job(ctx, job_file, job)
    except ValueError as e:
        _write(files["result"], {"ok": False, "message": f"Refused: {e}", "refused": True})
        return 2
    env = env or default_env(ctx)
    runner = runner or (sandbox_runner() if ctx.sandbox else _real_runner)
    awake(True)
    try:
        res = execute(ctx, env, job["key"], job["action"], job.get("options") or {}, runner=runner,
                      progress=lambda p: _write(files["progress"], p))
    except Exception as e:  # noqa: BLE001 - always leave a result for the caller
        res = {"ok": False, "message": f"Linis's helper failed: {e}"}
    finally:
        awake(False)
    _write(files["result"], res)
    return 0


# ------------------------------------------------------------------ the normal side
def _default_elevate(ctx: Context, env: Env | None, runner: Runner | None):
    if ctx.sandbox:
        return lambda job: main([job], ctx=ctx, env=env, runner=runner, awake=lambda on: None)

    def elevate(job: str) -> int:
        from linis import runtime

        from . import apps

        return apps._shell_run(runtime.self_argv("--system-helper", job), verb="runas")
    return elevate


def _open(target: str) -> None:  # pragma: no cover - opens a Windows page
    os.startfile(target)  # noqa: S606 - fixed allow-listed targets only (OPENERS)


def run(ctx: Context, key: str, action: str, options: dict | None = None, *, env: Env | None = None,
        elevate: Callable[[str], int] | None = None, runner: Runner | None = None,
        opener: Callable[[str], None] | None = None, on_progress: Callable[[dict], None] | None = None,
        conn=None) -> dict:
    """Do one action. Raises ValueError for a bad request (unknown key/action/option, blocked)."""
    env = env or default_env(ctx)
    options = {k: bool(v) for k, v in (options or {}).items() if v}
    row, act = validate(find(ctx, env), key, action, options)
    if action in OPENERS:
        if not ctx.sandbox:
            (opener or _open)(OPENERS[action])
        audit.log(ctx, "system_open", target=OPENERS[action])
        return {"ok": True, "message": f"Opened {OPENERS[action]}.", "action": action, "key": key}
    if action == "wsl_shutdown":
        r = runner or (sandbox_runner() if ctx.sandbox else _real_runner)
        code, text = r(["wsl", "--shutdown"], lambda el: None)
        audit.log(ctx, "system_cmd", op=action, argv=["wsl", "--shutdown"], code=code)
        return {"ok": code == 0, "message": "WSL was shut down." if code == 0 else "WSL didn't shut down.",
                "output_tail": text[-TAIL:], "action": action, "key": key}
    pf = preflight(env, action)
    if pf["block"]:
        raise ValueError(pf["block"])

    jd = jobs_dir(ctx)
    jd.mkdir(parents=True, exist_ok=True)
    prune(ctx)
    job = jd / f"system-{action}-{int(time.time() * 1000)}.json"
    _write(job, {"kind": "system", "version": 1, "sandbox": str(ctx.home) if ctx.sandbox else None,
                 "key": key, "action": action, "options": options})
    files = paths(job)
    audit.log(ctx, "system_start", key=key, op=action, options=options)
    stop = threading.Event()

    def poll():
        while not stop.wait(1):
            p = read_progress(job)
            if p and on_progress:
                on_progress(p)
    th = threading.Thread(target=poll, daemon=True)
    th.start()
    try:
        code = (elevate or _default_elevate(ctx, env, runner))(str(job))
    finally:
        stop.set()
        th.join(timeout=3)
    if code == DECLINED:
        res = {"ok": False, "skipped": True, "message": "Skipped: the admin prompt was declined."}
    else:
        try:
            res = json.loads(files["result"].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = {"ok": False, "message": "The admin helper didn't report back."}
    res.setdefault("action", action)
    res.setdefault("key", key)
    for f in (job, files["progress"], files["script"], files["detach"]):
        try:
            f.unlink()
        except OSError:
            pass
    audit.log(ctx, "system_done", key=key, op=action, ok=res.get("ok"), freed=res.get("freed"),
              message=res.get("message"))
    _history(ctx, conn, act.label, res)
    return res


def _history(ctx: Context, conn, label: str, res: dict) -> None:
    """An info entry in History: nothing to undo (no items), the undo hint is in the label."""
    if res.get("skipped") or not res.get("ok"):
        return
    own = conn is None
    c = conn or db.open_db(ctx)
    try:
        now = time.time()
        c.execute("INSERT INTO batches(started_at, finished_at, status, label, file_count, total_bytes) "
                  "VALUES (?,?,?,?,?,?)", (now, now, "info", LABELS.get(res["action"], label), 0,
                                           int(res.get("freed") or 0)))
        c.commit()
    finally:
        if own:
            c.close()


if __name__ == "__main__":
    sys.exit(main())
