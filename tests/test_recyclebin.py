"""Milestone 3 spike: prove the Recycle Bin round-trip on this Windows build.

These tests use the REAL Recycle Bin, but only with throw-away files created
in pytest's temp folder, and every file is restored (or cleaned up) again.
"""

from __future__ import annotations

import os
import struct
import time
from pathlib import Path

import pytest

from linis.core import recyclebin as rb


def _info_v2(path: str, size: int, ts: float) -> bytes:
    ft = int((ts + 11644473600) * 10_000_000)
    p = (path + "\x00").encode("utf-16-le")
    return struct.pack("<qqqi", 2, size, ft, len(p) // 2) + p


def test_parse_info_v2(tmp_path):
    info = tmp_path / "$IABC123.txt"
    info.write_bytes(_info_v2(r"C:\Users\x\Downloads\a.txt", 42, 1_700_000_000))
    e = rb.parse_info_file(info)
    assert e is not None
    assert e.original == Path(r"C:\Users\x\Downloads\a.txt")
    assert e.size == 42
    assert abs(e.deleted_at - 1_700_000_000) < 1
    assert e.data_path.name == "$RABC123.txt"


def test_parse_info_v1(tmp_path):
    info = tmp_path / "$IXYZ.bin"
    ft = int((1_600_000_000 + 11644473600) * 10_000_000)
    path = r"C:\old\file.bin".encode("utf-16-le").ljust(520, b"\x00")
    info.write_bytes(struct.pack("<qqq", 1, 7, ft) + path)
    e = rb.parse_info_file(info)
    assert e is not None and e.original == Path(r"C:\old\file.bin") and e.size == 7


def test_parse_garbage_returns_none(tmp_path):
    bad = tmp_path / "$Ibad"
    bad.write_bytes(b"nope")
    assert rb.parse_info_file(bad) is None


def test_restore_target_suffixes(tmp_path):
    f = tmp_path / "a.txt"
    assert rb.restore_target(f) == f
    f.write_text("x")
    assert rb.restore_target(f).name == "a (restored).txt"
    (tmp_path / "a (restored).txt").write_text("y")
    assert rb.restore_target(f).name == "a (restored 2).txt"


def test_bin_dir_is_readable():
    d = rb.bin_dir("C:")
    assert d.name.startswith("S-1-5-")
    assert d.is_dir()


def test_real_round_trip(tmp_path):
    """send2trash -> find in bin -> restore -> identical bytes at original path."""
    f = tmp_path / f"linis-spike-{time.time_ns()}.bin"
    payload = os.urandom(4096)
    f.write_bytes(payload)

    entry = rb.recycle(f)
    assert not f.exists()
    assert entry.original == f
    assert entry.size == len(payload)
    assert entry.data_path.exists()

    restored = rb.restore(entry)
    assert restored == f
    assert f.read_bytes() == payload
    assert not entry.info_path.exists()
    assert rb.find_entry(f) is None


def test_round_trip_when_original_path_is_taken(tmp_path):
    f = tmp_path / f"linis-spike-{time.time_ns()}.txt"
    f.write_text("original")
    entry = rb.recycle(f)
    f.write_text("someone made a new file here")
    restored = rb.restore(entry)
    assert restored.name.endswith("(restored).txt")
    assert restored.read_text() == "original"
    assert f.read_text() == "someone made a new file here"


def test_restore_fails_cleanly_if_bin_emptied(tmp_path):
    f = tmp_path / f"linis-spike-{time.time_ns()}.txt"
    f.write_text("bye")
    entry = rb.recycle(f)
    os.remove(entry.data_path)  # simulate "Empty Recycle Bin" for this one item
    os.remove(entry.info_path)
    with pytest.raises(rb.RecycleError):
        rb.restore(entry)


def test_capacity_is_readable():
    cap = rb.capacity("C:")
    assert cap.max_bytes > 0
    assert cap.used_bytes >= 0
    assert cap.source in {"registry", "default-estimate"}


def test_storage_sense_is_readable():
    s = rb.storage_sense()
    assert isinstance(s.enabled, bool)
    assert s.recycle_days >= 0
