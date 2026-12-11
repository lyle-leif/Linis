"""Force remove's admin helper: ``pythonw -m linis.core.force_helper <job.json>``.

Started by Linis through the normal Windows admin prompt (UAC) for apps in Program
Files / with an HKLM Uninstall entry. It never trusts its job file: every path is
checked again with the same hard blocks as the plan (``force_remove.path_block``),
and one bad path refuses the WHOLE job before anything changes.

Then: back up the registry key (refuse if that fails), move each path to the Recycle
Bin (proved to have landed there), delete permanently only paths that are both listed
in ``allow_permanent`` AND too big for the bin, and delete the registry key only when
the app's program folder is gone. The outcome goes to ``<job>.result.json``.
No console window (pythonw); nothing is printed.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import audit, cleanup, force_remove, recyclebin
from .config import Context, make_context

KINDS = {"program", "data", "shortcut"}


class JobRefused(Exception):
    pass


def _result_path(job: Path) -> Path:
    return job.with_name(job.stem + ".result.json")


def _write(job: Path, data: dict) -> None:
    try:
        _result_path(job).write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _nc(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def validate(ctx: Context, job_file: Path, job: dict) -> dict:
    """Return a clean job, or raise JobRefused (nothing has been changed)."""
    if not force_remove._inside(str(job_file), str(force_remove.jobs_dir(ctx))):
        raise JobRefused("The job file is not in Linis's own jobs folder.")
    if not isinstance(job, dict) or job.get("version") != 1:
        raise JobRefused("The job file is not a Linis Force remove job.")
    if bool(job.get("sandbox")) != bool(ctx.sandbox) or (
            ctx.sandbox and _nc(str(job.get("sandbox"))) != _nc(str(ctx.home))):
        raise JobRefused("The job file was made for another Linis setup.")
    raw = job.get("paths")
    if not isinstance(raw, list):
        raise JobRefused("The job file has no list of paths.")
    paths: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], str)
                and isinstance(item[1], int) and item[2] in KINDS):
            raise JobRefused("The job file has a malformed path entry.")
        path, size, kind = os.path.normpath(item[0]), max(0, item[1]), item[2]
        why = force_remove.path_block(ctx, path)
        if why:
            raise JobRefused(f"Refused {path}: {why}.")
        if kind == "shortcut" and not (path.lower().endswith(".lnk") or os.path.isdir(path)):
            raise JobRefused(f"Refused {path}: not a shortcut.")
        if _nc(path) in seen:
            continue
        seen.add(_nc(path))
        paths.append((path, size, kind))
    # No path may sit inside another one (each is moved on its own).
    for a in seen:
        for b in seen:
            if a != b and a.startswith(b + os.sep):
                raise JobRefused(f"Refused {a}: it is inside another path of the same job.")
    allow = job.get("allow_permanent") or []
    if not isinstance(allow, list) or any(not isinstance(p, str) or _nc(p) not in seen for p in allow):
        raise JobRefused("The job file allows permanent deletion of a path it doesn't list.")
    program = job.get("program_paths") or []
    if not isinstance(program, list) or any(not isinstance(p, str) or _nc(p) not in seen for p in program):
        raise JobRefused("The job file names a program path it doesn't list.")
    key = job.get("registry_key")
    backup = job.get("reg_backup")
    if key is not None:
        if not force_remove.valid_registry_key(key):
            raise JobRefused("The job file names a registry key that isn't an app's Uninstall entry.")
        if not (isinstance(backup, str) and backup.lower().endswith(".reg")
                and _nc(os.path.dirname(backup)) == _nc(str(force_remove.backups_dir(ctx)))):
            raise JobRefused("The job file's registry backup is not in Linis's own backups folder.")
        if os.path.lexists(backup):
            raise JobRefused("The job file's registry backup file already exists.")
    if not paths and key is None:
        raise JobRefused("The job file has nothing to do.")
    return {"app": str(job.get("app") or "app"), "paths": paths, "allow": {_nc(p) for p in allow},
            "program": [p for p in program], "key": key, "backup": backup if key else None}


def execute(ctx: Context, job: dict, reg) -> dict:
    out: dict = {"error": None, "moved": [], "permanent": [], "skipped": [], "registry_removed": False,
                 "reg_backup": None}
    key, backup = job["key"], job["backup"]
    if key:
        force_remove.backups_dir(ctx).mkdir(parents=True, exist_ok=True)
        if not reg.export(key, backup):
            out["error"] = f"Linis couldn't back up {job['app']}'s Windows Uninstall entry, so it stopped."
            audit.log(ctx, "force_helper_refused", app=job["app"], reason="registry backup failed", key=key)
            return out
        out["reg_backup"] = backup
        audit.log(ctx, "force_registry_backup", app=job["app"], key=key, file=backup, elevated=True)
    caps: dict[str, recyclebin.BinCapacity] = {}
    done: set[str] = set()
    for path, given, _kind in job["paths"]:
        if not os.path.lexists(path):
            out["skipped"].append([path, cleanup.SKIP_MISSING])
            continue
        if recyclebin.is_reparse_point(path):
            out["skipped"].append([path, cleanup.SKIP_LINK])
            continue
        size = max(given, cleanup._tree_size(path))
        drive = Path(path).drive.upper() or ctx.system_drive
        cap = caps.get(drive) or caps.setdefault(drive, recyclebin.capacity(drive))
        too_big = cap.nuke_on_delete or size > cap.max_bytes
        if too_big and _nc(path) not in job["allow"]:
            out["skipped"].append([path, cleanup.SKIP_BIN_OFF if cap.nuke_on_delete else cleanup.SKIP_TOO_BIG])
            continue
        if too_big:
            try:
                recyclebin.remove_tree(path)
            except OSError as e:
                out["skipped"].append([path, f"locked or access denied — could not delete permanently: "
                                             f"{e.strerror or e}"])
                continue
            out["permanent"].append([path, size])
            done.add(path)
            audit.log(ctx, "delete_permanently", path=path, size=size, elevated=True)
            continue
        try:
            entry = recyclebin.recycle(path)
        except (OSError, recyclebin.RecycleError) as e:
            out["skipped"].append([path, f"locked or access denied — {getattr(e, 'strerror', None) or e}"])
            continue
        out["moved"].append([path, size, entry.deleted_at])
        done.add(path)
        audit.log(ctx, "recycle", path=path, size=size, elevated=True)
    if key and force_remove.should_delete_key(job["program"], done, bool(job["paths"])):
        out["registry_removed"] = bool(reg.delete(key))
        audit.log(ctx, "force_registry_delete", app=job["app"], key=key, ok=out["registry_removed"], elevated=True)
    return out


def main(argv: list[str] | None = None, *, ctx: Context | None = None, reg=None) -> int:
    """Exit codes: 0 done (see the result file), 2 refused, 3 bad arguments."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        return 3
    job_file = Path(argv[0])
    try:
        ctx = ctx or make_context()
    except (OSError, ValueError):
        return 3
    try:
        job = json.loads(job_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _write(job_file, {"error": "Linis's admin helper couldn't read its job file."})
        return 2
    try:
        clean = validate(ctx, job_file, job)
    except JobRefused as e:
        audit.log(ctx, "force_helper_refused", job=str(job_file), reason=str(e))
        _write(job_file, {"error": f"Linis's admin helper refused the job: {e}"})
        return 2
    reg = reg if reg is not None else force_remove.default_reg(ctx)
    audit.log(ctx, "force_helper_start", app=clean["app"], paths=[p for p, _, _ in clean["paths"]],
              registry_key=clean["key"])
    out = execute(ctx, clean, reg)
    _write(job_file, out)
    audit.log(ctx, "force_helper_done", app=clean["app"], moved=len(out["moved"]),
              permanent=len(out["permanent"]), skipped=len(out["skipped"]),
              registry_removed=out["registry_removed"], error=out["error"])
    return 2 if out["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
