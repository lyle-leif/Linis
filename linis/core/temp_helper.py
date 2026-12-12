"""Old files in ``C:\\Windows\\Temp``: deleted by an admin helper, ``Linis.exe --temp-helper <job.json>``.

Only when the user turned on ``temp_windows`` and picked those items (PRD S24).
Windows shows its normal admin prompt; if the user declines, the items are skipped.

The helper never trusts its job file: the job must be in Linis's own jobs folder, and
every path must be strictly inside Windows\\Temp, not a link, contain no links, and
still be older than the cutoff. Then it deletes file by file (in-use files stay) and
writes ``<job>.result.json``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from . import audit
from .config import Context, canonical, is_within, make_context

DECLINED = 1223


def _result_path(job: Path) -> Path:
    return job.with_name(job.stem + ".result.json")


def check(ctx: Context, job_file: Path, job: dict) -> list[str]:
    """Paths the helper may delete; raises ValueError when the job itself is wrong."""
    from . import force_remove, temp_clean

    if not force_remove._inside(str(job_file), str(force_remove.jobs_dir(ctx))):
        raise ValueError("The job file is not in Linis's own jobs folder.")
    if not isinstance(job, dict) or job.get("kind") != "temp" or job.get("version") != 1:
        raise ValueError("The job file is not a Linis temp job.")
    if bool(job.get("sandbox")) != bool(ctx.sandbox):
        raise ValueError("The job file was made for another Linis setup.")
    root = canonical(temp_clean.windows_temp(ctx))
    paths = job.get("paths")
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ValueError("The job file has no list of paths.")
    for p in paths:
        real = canonical(p)
        if real == root or not is_within(real, root):
            raise ValueError(f"Not inside Windows\\Temp: {p}")
    return paths


def main(argv: list[str] | None = None, *, ctx: Context | None = None) -> int:
    """Exit codes: 0 done (see the result file), 2 refused, 3 bad arguments."""
    from . import temp_clean

    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        return 3
    job_file = Path(argv[0])
    try:
        job = json.loads(job_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 3
    ctx = ctx or make_context(job.get("sandbox") or None)
    out = {"deleted": [], "skipped": [], "bytes": 0, "locked": 0}
    try:
        paths = check(ctx, job_file, job)
    except ValueError as e:
        out["refused"] = str(e)
        _result_path(job_file).write_text(json.dumps(out), encoding="utf-8")
        return 2
    cutoff = float(job.get("cutoff") or 0)
    root = str(temp_clean.windows_temp(ctx))
    for p in paths:
        if temp_clean._is_link(p):
            out["skipped"].append((p, "is a link/junction — never followed or removed"))
            continue
        node = temp_clean._walk(p, cancel=None, tick=None)
        if node is None or node.links:
            out["skipped"].append((p, "contains links/junctions — left alone"))
            continue
        if node.newest >= cutoff:
            out["skipped"].append((p, "changed since the scan (newer than the cutoff)"))
            continue
        removed, left, _ = temp_clean.delete_tree(p)
        out["bytes"] += removed
        out["locked"] += left
        if removed and left == 0:
            out["deleted"].append((p, removed))
        elif removed:
            out["deleted"].append((p, removed))
            out["skipped"].append((p, f"{left} file(s) in use were left"))
        else:
            out["skipped"].append((p, "in use — nothing could be deleted"))
        audit.log(ctx, "delete_permanently", path=p, size=removed, reason="old temporary file (Windows\\Temp)",
                  left=left, root=root, elevated=True)
    _result_path(job_file).write_text(json.dumps(out), encoding="utf-8")
    return 0


def _default_elevate(ctx: Context):
    if ctx.sandbox:
        return lambda job: main([job], ctx=ctx)

    def elevate(job: str) -> int:
        from linis import runtime

        from . import apps

        return apps._shell_run(runtime.self_argv("--temp-helper", job), verb="runas")
    return elevate


def run(ctx: Context, conn, items, cutoff: float, *, batch_id: int, elevate=None) -> dict:
    """Hand Windows\\Temp items to the admin helper and record what it did in ``batch_id``."""
    from . import force_remove

    jd = force_remove.jobs_dir(ctx)
    jd.mkdir(parents=True, exist_ok=True)
    job = jd / f"temp-{batch_id}-{int(time.time())}.json"
    job.write_text(json.dumps({"kind": "temp", "version": 1, "sandbox": str(ctx.home) if ctx.sandbox else None,
                               "cutoff": cutoff, "paths": [i.path for i in items]}), encoding="utf-8")
    code = (elevate or _default_elevate(ctx))(str(job))
    res_file = _result_path(job)
    out = {"deleted": [], "skipped": [], "bytes": 0, "locked": 0}
    if code == DECLINED:
        out["skipped"] = [(i.path, "you declined the admin prompt") for i in items]
    else:
        try:
            out = json.loads(res_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out["skipped"] = [(i.path, "the admin helper didn't report back") for i in items]
        if out.get("refused"):
            out["skipped"] = [(i.path, f"refused: {out['refused']}") for i in items]
    now = time.time()
    for path, size in out.get("deleted", []):
        conn.execute("INSERT INTO batch_items(batch_id, path, size, status, note, purged_at) VALUES (?,?,?,?,?,?)",
                     (batch_id, path, size, "deleted_permanently", "old temporary file (Windows\\Temp)", now))
    for path, why in out.get("skipped", []):
        conn.execute("INSERT INTO batch_items(batch_id, path, size, status, note) VALUES (?,?,?,?,?)",
                     (batch_id, path, 0, "skipped", why))
    conn.commit()
    for f in (job, res_file):
        try:
            os.remove(f)
        except OSError:
            pass
    return out


if __name__ == "__main__":
    sys.exit(main())
