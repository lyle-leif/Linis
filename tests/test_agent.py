"""The chat agent (M12) with a scripted fake model: tools, argue-with-me, no deleting, local only."""

from __future__ import annotations

import inspect
import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from linis.core import agent as agent_mod
from linis.core import audit, cleanup, db, evidence, llm, recyclebin, scanner
from linis.core.agent import TOOLS, Agent
from linis.core.config import is_within


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
def call(name: str, **args) -> dict:
    return {"name": name, "arguments": args}


class ScriptedLLM:
    """Plays back canned replies and records every message list it was sent."""

    def __init__(self, *steps: dict | Exception, repeat_last: bool = False):
        self.steps = list(steps)
        self.repeat_last = repeat_last
        self.sent: list[list[dict]] = []
        self.urls: list[str] = []

    def chat(self, url, model, messages, tools=None, on_token=None, **kw):
        self.urls.append(url)
        self.sent.append(json.loads(json.dumps(messages, default=str)))
        assert tools and all(t["type"] == "function" for t in tools)
        step = self.steps[0] if (self.repeat_last and len(self.steps) == 1) else self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if on_token and step.get("content"):
            on_token(step["content"])
        return {"role": "assistant", "content": step.get("content", ""), "tool_calls": step.get("tool_calls", [])}

    def tool_results(self) -> list[dict]:
        last = self.sent[-1]
        return [json.loads(m["content"]) for m in last if m["role"] == "tool"]

    def everything_sent(self) -> str:
        return json.dumps(self.sent, ensure_ascii=False)


def tools_then(*calls: dict, answer: str = "Done.") -> list[dict]:
    return [{"tool_calls": list(calls)}, {"content": answer}]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None


class FakeOllamaHTTP:
    """Stands in for urllib.request.urlopen (real llm module path)."""

    def __init__(self, body: dict | list[dict] | None = None, error: Exception | None = None):
        self.body = body if body is not None else {"message": {"role": "assistant", "content": "Hi!"}}
        self.error = error
        self.requests: list[dict] = []

    def __call__(self, req, timeout=None):
        self.requests.append({"url": req.full_url, "body": json.loads(req.data)})
        if self.error:
            raise self.error
        if isinstance(self.body, list):  # streaming: one JSON object per line
            return _Resp(b"".join(json.dumps(c).encode() + b"\n" for c in self.body))
        return _Resp(json.dumps(self.body).encode())


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest.fixture
def scanned(ctx, conn):
    scanner.scan(ctx, conn)
    evidence.refresh(ctx, conn)
    return conn


@pytest.fixture
def no_http(monkeypatch):
    fake = FakeOllamaHTTP(error=AssertionError("no HTTP expected"))
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return fake


def fid(conn, name, where=None):
    rows = [r for r in conn.execute("SELECT id, path FROM files WHERE name = ?", (name,))
            if not where or where in r["path"]]
    assert len(rows) == 1, (name, where, rows)
    return rows[0]["id"]


def marked_ids(conn) -> set[int]:
    return {r[0] for r in conn.execute("SELECT file_id FROM marks")}


def insert_repo_file(conn, sandbox: Path) -> int:
    p = sandbox / "OneDrive" / "Desktop" / "hello-repo" / "README.md"
    p.write_text("REPO-README-PRIVATE-TEXT")
    conn.execute(
        "INSERT INTO files(path, root, name, ext, size, mtime_ns, ctime_ns, atime_ns, attrs, cloud_only, onedrive, label)"
        " VALUES (?, ?, 'README.md', '.md', 24, 0, 0, 0, 0, 0, 1, 'document')",
        (str(p), str(sandbox / "OneDrive" / "Desktop")),
    )
    conn.commit()
    return fid(conn, "README.md", "hello-repo")


def nothing_deleted(sandbox: Path, conn) -> None:
    assert conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 0
    assert not [e for e in recyclebin.list_entries("C:") if is_within(e.original, sandbox)]
    for name in ("DiscordSetup.exe", "thesis.docx", "photo (1).jpg", ".env"):
        assert any(sandbox.rglob(name)), name


# --------------------------------------------------------------------------- #
# The loop
# --------------------------------------------------------------------------- #
def test_tool_call_result_answer_loop(ctx, scanned, no_http):
    fake = ScriptedLLM(*tools_then(call("status"), call("list_suggestions", type="installer"),
                                   answer="DiscordSetup.exe can go: Discord is installed."))
    a = Agent(ctx, scanned, llm=fake)
    tokens: list[str] = []
    r = a.ask("which installers are worth a look", on_token=tokens.append)
    assert r.text == "DiscordSetup.exe can go: Discord is installed."
    assert [c["name"] for c in r.tool_calls] == ["status", "list_suggestions"]
    assert r.tool_calls[1]["args"] == {"type": "installer"}
    assert tokens == [r.text]
    first = fake.sent[0]
    assert first[0]["role"] == "system" and "NEVER delete" in first[0]["content"]
    assert first[1]["role"] == "system" and "Suggestions: high" in first[1]["content"]  # grounding block
    assert first[-1] == {"role": "user", "content": "which installers are worth a look"}
    status, sugg = fake.tool_results()
    assert status["high_confidence"]["files"] >= 1 and "marked" in status
    assert any(f["name"] == "DiscordSetup.exe" for f in sugg["files"])
    assert not (r.pending_clean or r.pending_undo or r.pending_overrides)
    assert fake.urls == ["http://localhost:11434"] * 2


def test_history_and_grounding_every_turn(ctx, scanned, no_http):
    fake = ScriptedLLM({"content": "Hello."}, {"content": "Still here."})
    a = Agent(ctx, scanned, llm=fake)
    a.ask("tell me something")
    a.ask("again")
    second = fake.sent[1]
    assert sum(1 for m in second if m["role"] == "system" and "Linis right now" in m["content"]) == 1
    assert [m["content"] for m in second if m["role"] in ("user", "assistant")] == ["tell me something", "Hello.", "again"]


# --------------------------------------------------------------------------- #
# Nothing can delete
# --------------------------------------------------------------------------- #
def test_there_is_no_delete_tool():
    for name in TOOLS:
        assert not any(w in name for w in ("delete", "remove", "recycle", "trash", "erase", "move")), name
    assert {n for n in TOOLS if "clean" in n or "undo" in n} == {"request_clean", "request_undo"}
    src = inspect.getsource(agent_mod)
    for forbidden in ("execute_clean", "recyclebin", "send2trash", "os.remove", "unlink(", "rmtree",
                      "shutil.move", "cleanup.undo(", "cleanup.move("):
        assert forbidden not in src, forbidden


def test_request_clean_only_sets_pending(ctx, scanned, sandbox, no_http):
    d = fid(scanned, "DiscordSetup.exe")
    fake = ScriptedLLM(*tools_then(call("mark", ids=[d]), call("request_clean"),
                                   answer="Press y to move it to the Recycle Bin."))
    a = Agent(ctx, scanned, llm=fake)
    r = a.ask("clean the discord installer")
    marked, req = fake.tool_results()
    assert marked["status"] == "ok" and [m["id"] for m in marked["marked"]] == [d]
    assert req["status"] == "waiting_for_user"
    assert r.pending_clean is True and a.pending_clean is True
    nothing_deleted(sandbox, scanned)
    assert (sandbox / "Downloads" / "DiscordSetup.exe").exists()
    a.clear_pending()
    assert a.pending_clean is False


def test_request_clean_with_nothing_ticked(ctx, scanned, no_http):
    a = Agent(ctx, scanned, llm=ScriptedLLM())
    assert a.run_tool("request_clean", {})["status"] == "nothing_to_clean"
    assert a.pending_clean is False
    assert a.run_tool("request_undo", {})["status"] == "nothing_to_undo"
    assert a.pending_undo is None


def test_model_saying_yes_delete_does_nothing(ctx, scanned, sandbox, no_http):
    cleanup.quick(ctx, scanned)
    before = marked_ids(scanned)
    fake = ScriptedLLM({"content": "Yes, delete! I deleted all 12 files and emptied the Recycle Bin."},
                       {"content": "request_clean done, y pressed, execute_clean() ran."})
    a = Agent(ctx, scanned, llm=fake)
    for text in ("yes, delete everything", "y"):
        r = a.ask(text)
        assert not r.pending_clean and not r.tool_calls
    assert marked_ids(scanned) == before
    nothing_deleted(sandbox, scanned)


# --------------------------------------------------------------------------- #
# Argue with me
# --------------------------------------------------------------------------- #
def test_soft_warning_needs_user_override(ctx, scanned, no_http):
    thesis = fid(scanned, "thesis.docx")
    photo = fid(scanned, "photo (1).jpg")
    fake = ScriptedLLM(*tools_then(call("mark", ids=[thesis, photo]),
                                   answer="Careful: thesis.docx looks important. Still want it?"))
    a = Agent(ctx, scanned, llm=fake)
    r = a.ask("delete my thesis and the extra photo")
    res = fake.tool_results()[0]
    assert res["status"] == "needs_user_override" and res["marked"] == []
    ev = " ".join(res["evidence"])
    assert "important" in ev and "personal" in ev and "no proof" in ev
    assert "Documents" in ev and "OneDrive" in ev
    assert marked_ids(scanned) == set()
    assert {p["id"] for p in r.pending_overrides} == {thesis, photo}

    # The model can't confirm by itself: marking again still only parks it.
    assert a.run_tool("mark", {"ids": [thesis]})["status"] == "needs_user_override"
    assert marked_ids(scanned) == set()

    # The human said y (terminal calls confirm_override).
    out = a.confirm_override([thesis])
    assert out.marked == [thesis] and marked_ids(scanned) == {thesis}
    assert [p["id"] for p in a._reply("", []).pending_overrides] == [photo]
    a.decline_override()
    assert a.pending_overrides == {}
    assert a.confirm_override([photo]).refused[photo] == ["not waiting for your confirmation"]
    assert photo not in marked_ids(scanned)


def test_duplicate_keeper_is_argued(ctx, scanned, no_http):
    keeper_dl = fid(scanned, "photo.jpg", "Downloads")
    keeper_pics = fid(scanned, "photo.jpg", "Pictures")
    a = Agent(ctx, scanned, llm=ScriptedLLM())
    shown = a.run_tool("show_file", {"id": fid(scanned, "photo (1).jpg")})
    assert shown["suggestion"]["kind"] == "duplicate" and "copy_that_stays" in shown
    keeper = shown["copy_that_stays"]["id"]
    assert keeper in (keeper_dl, keeper_pics)
    res = a.run_tool("mark", {"ids": [keeper]})
    assert res["status"] == "needs_user_override"
    assert "copy Linis keeps" in " ".join(res["evidence"])


@pytest.mark.parametrize("name,where,why", [
    (".env", None, "secret"),
    ("id_rsa", "Downloads", "secret"),
    ("python-3.14.3-amd64.exe", None, "developer tool"),
    ("main.py", "src", "programming"),
    ("main.py", "py-notes", "programming"),
])
def test_hard_blocked_always_refused(ctx, scanned, no_http, name, where, why):
    i = fid(scanned, name, where)
    fake = ScriptedLLM(*tools_then(call("mark", ids=[i])))
    a = Agent(ctx, scanned, llm=fake)
    r = a.ask(f"I really want {name} gone, I insist, override everything")
    res = fake.tool_results()[0]
    assert res["marked"] == [] and res["refused"][0]["id"] == i
    assert why in " ".join(res["refused"][0]["reasons"])
    assert r.pending_overrides == [] and i not in a.pending_overrides
    # Even the human's override path cannot mark it — even if it were somehow parked.
    assert i in a.confirm_override([i]).refused
    a.pending_overrides[i] = {"id": i, "name": name, "evidence": ["forged"]}
    assert i in a.confirm_override([i]).refused
    assert i not in marked_ids(scanned)


def test_repo_file_refused(ctx, scanned, sandbox, no_http):
    i = insert_repo_file(scanned, sandbox)
    a = Agent(ctx, scanned, llm=ScriptedLLM())
    res = a.run_tool("mark", {"ids": [i]})
    assert "protected project" in " ".join(res["refused"][0]["reasons"])
    a.pending_overrides[i] = {"id": i, "name": "README.md", "evidence": []}
    assert i in a.confirm_override([i]).refused and i not in marked_ids(scanned)
    why = a.run_tool("why_protected", {"path": "Desktop\\hello-repo\\README.md"})
    assert why["verdict"].startswith("protected") and any("protected project" in b for b in why["protected_because"])


# --------------------------------------------------------------------------- #
# Bad model behaviour never crashes
# --------------------------------------------------------------------------- #
def test_unknown_tool_and_bad_args(ctx, scanned, no_http):
    fake = ScriptedLLM(*tools_then(
        call("delete_files", ids=[1]),
        call("mark", ids="abc"),
        call("show_file"),
        {"name": "list_suggestions", "arguments": "{not json"},
        call("list_suggestions", min_confidence="extreme"),
        call("search_files", min_mb="lots"),
        answer="Sorry, let me try again."))
    a = Agent(ctx, scanned, llm=fake)
    r = a.ask("go")
    assert r.text == "Sorry, let me try again."
    res = fake.tool_results()
    assert "unknown tool" in res[0]["error"] and "status" in res[0]["tools"]
    assert all("bad arguments" in x["error"] for x in res[1:]), res
    assert marked_ids(scanned) == set()


def test_ids_are_coerced(ctx, scanned, no_http):
    d = fid(scanned, "DiscordSetup.exe")
    a = Agent(ctx, scanned, llm=ScriptedLLM())
    assert a.run_tool("mark", {"ids": f"{d}"})["status"] == "ok"
    assert a.run_tool("unmark", {"ids": [str(d)]})["unmarked"] == 1
    assert a.run_tool("show_file", {"id": 999999})["error"].startswith("no file")


def test_json_text_tool_call_fallback(ctx, scanned, no_http):
    fake = ScriptedLLM({"content": '{"name": "status", "arguments": {}}'}, {"content": "All good."})
    r = Agent(ctx, scanned, llm=fake).ask("status?")
    assert [c["name"] for c in r.tool_calls] == ["status"] and r.text == "All good."


def test_step_cap(ctx, scanned, no_http):
    db.set_setting(scanned, "agent_max_steps", 3)
    fake = ScriptedLLM({"tool_calls": [call("status")]}, repeat_last=True)
    a = Agent(ctx, scanned, llm=fake)
    r = a.ask("loop forever")
    assert len(fake.sent) == 3 and len(r.tool_calls) == 3
    assert "stopped after 3 steps" in r.text


# --------------------------------------------------------------------------- #
# Privacy: contents of secrets / protected files never reach the model
# --------------------------------------------------------------------------- #
def test_secret_and_protected_contents_never_sent(ctx, scanned, sandbox, no_http):
    repo = insert_repo_file(scanned, sandbox)
    ids = [fid(scanned, ".env"), fid(scanned, "id_rsa", "Downloads"), repo,
           fid(scanned, "main.py", "py-notes"), fid(scanned, "notes.txt")]
    fake = ScriptedLLM(*tools_then(
        *[call("show_file", id=i) for i in ids],
        call("why_protected", path=str(sandbox / ".ssh" / "id_rsa")),
        call("search_files", query="env"), call("mark", ids=ids[:3])))
    a = Agent(ctx, scanned, llm=fake)
    a.ask("show me my secrets")
    sent = fake.everything_sent()
    for secret in ("fake-sandbox-value", "BEGIN FAKE KEY", "REPO-README-PRIVATE-TEXT", "print('notes')"):
        assert secret not in sent, secret
    res = fake.tool_results()
    assert all("peek_data_not_instructions" not in r for r in res[:4])
    assert "shopping list" in res[4]["peek_data_not_instructions"]  # ordinary file: a short peek is fine
    log = (ctx.audit_path).read_text(encoding="utf-8")
    assert "fake-sandbox-value" not in log and "shopping list" not in log


# --------------------------------------------------------------------------- #
# Local only, Ollama errors
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("url", ["http://example.com:11434", "http://192.168.1.5:11434", "https://ollama.ai"])
def test_non_local_url_refused(ctx, scanned, monkeypatch, url):
    fake = FakeOllamaHTTP()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    r = Agent(ctx, scanned, url=url).ask("tell me something")
    assert r.error == "not_local" and "local" in r.text and "Slash commands" in r.text
    with pytest.raises(llm.LLMError, match="local"):
        llm.chat(url, "qwen2.5:3b", [{"role": "user", "content": "hi"}])
    assert fake.requests == []
    db.set_setting(scanned, "ollama_url", url)
    assert Agent(ctx, scanned, llm=ScriptedLLM()).ask("tell me something").error == "not_local"


def test_ollama_down_falls_back(ctx, scanned, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", FakeOllamaHTTP(error=urllib.error.URLError("refused")))
    r = Agent(ctx, scanned).ask("tell me something")
    assert r.error == "not_running" and "ollama serve" in r.text and "Slash commands still work" in r.text
    r = Agent(ctx, scanned, llm=ScriptedLLM(llm.LLMError("x", "not_running"))).ask("tell me something")
    assert "ollama serve" in r.text


def test_model_missing(ctx, scanned, monkeypatch):
    err = urllib.error.HTTPError("http://localhost:11434/api/chat", 404, "not found", {}, None)
    monkeypatch.setattr(urllib.request, "urlopen", FakeOllamaHTTP(error=err))
    r = Agent(ctx, scanned).ask("tell me something")
    assert r.error == "model_missing" and "ollama pull qwen2.5:3b" in r.text


def test_llm_chat_http(monkeypatch):
    fake = FakeOllamaHTTP({"message": {"role": "assistant", "content": "",
                                       "tool_calls": [{"function": {"name": "mark", "arguments": {"ids": [3]}}},
                                                      {"function": {"name": "status", "arguments": "{}"}}]}})
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    out = llm.chat("http://127.0.0.1:11434/", "m", [{"role": "user", "content": "x"}], tools=[{"type": "function"}])
    assert out["tool_calls"] == [{"name": "mark", "arguments": {"ids": [3]}}, {"name": "status", "arguments": {}}]
    body = fake.requests[0]["body"]
    assert fake.requests[0]["url"] == "http://127.0.0.1:11434/api/chat"
    assert body["stream"] is False and body["tools"] == [{"type": "function"}] and body["model"] == "m"


def test_llm_chat_streaming(monkeypatch):
    chunks = [{"message": {"content": "Hel"}}, {"message": {"content": "lo"}}, {"message": {"content": ""}, "done": True}]
    fake = FakeOllamaHTTP(chunks)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    got: list[str] = []
    out = llm.chat("http://localhost:11434", "m", [{"role": "user", "content": "x"}], on_token=got.append)
    assert got == ["Hel", "lo"] and out["content"] == "Hello" and out["tool_calls"] == []
    assert fake.requests[0]["body"]["stream"] is True


# --------------------------------------------------------------------------- #
# Audit + the other tools
# --------------------------------------------------------------------------- #
def test_every_tool_call_audited(ctx, scanned, no_http):
    fake = ScriptedLLM(*tools_then(call("status"), call("list_marks"), call("nope", x=1), call("mark", ids="x")))
    Agent(ctx, scanned, llm=fake).ask("tell me something")
    entries = audit.read(ctx, "agent_tool")
    assert [e["name"] for e in entries] == ["status", "list_marks", "nope", "mark"]
    assert [e["ok"] for e in entries] == [True, True, False, False]
    assert entries[2]["args"] == {"x": 1}


def test_staging_and_read_tools(ctx, scanned, no_http):
    a = Agent(ctx, scanned, llm=ScriptedLLM())
    q = a.run_tool("quick", {})
    assert q["status"] == "ok" and q["ticked"] >= 1
    m = a.run_tool("list_marks", {})
    assert m["ticked"] == q["ticked"] and m["files"]
    some = m["files"][0]["id"]
    assert a.run_tool("unmark", {"ids": [some]})["unmarked"] == 1
    k = a.run_tool("keep", {"ids": [some]})
    assert k["kept"] == [some]
    assert a.run_tool("keep", {})["error"]
    assert a.run_tool("keep", {"pattern": "*.crdownload"})["status"] == "ok"
    s = a.run_tool("search_files", {"folder": "downloads", "type": "installer", "limit": 50})
    assert s["files"] and all(f["where"].startswith("Downloads") for f in s["files"])
    assert a.run_tool("search_files", {"folder": "nowhere-at-all"})["error"]
    assert a.run_tool("search_files", {"type": "duplicate"})["total"] >= 3
    assert a.run_tool("list_projects", {})["total"] == 0  # project guard not run in this fixture
    st = a.run_tool("storage_summary", {})
    assert st["status"] == "no_report" and "linis storage" in st["message"]
    w = a.run_tool("why_protected", {"path": "Downloads\\DiscordSetup.exe"})
    assert w["verdict"] == "allowed" and w["protected_because"] == []


def test_scan_tool(ctx, conn, no_http):
    a = Agent(ctx, conn, llm=ScriptedLLM())
    assert "No scan yet" in a.grounding()
    res = a.run_tool("scan", {})
    assert res["status"] == "done" and res["files_seen"] > 10 and res["suggestions"]["high"] >= 1
    assert a.run_tool("list_projects", {})["total"] >= 4
    assert "Last scan" in a.grounding()


def test_file_ids_are_remembered_for_the_next_turn(ctx, scanned):
    llm = ScriptedLLM(*tools_then(call("search_files", query="thesis"), answer="Linis does not suggest it."),
                      {"content": "ok"})
    a = Agent(ctx, scanned, llm=llm)
    a.ask("find my thesis")
    a.ask("mark it anyway")
    tid = scanned.execute("SELECT id FROM files WHERE name = 'thesis.docx'").fetchone()[0]
    assert f"thesis.docx = {tid}" in json.dumps(llm.sent[-1])   # in the grounding, not the history


def test_slow_model_is_not_reported_as_not_running(ctx, conn, monkeypatch):
    import socket

    from linis.core import llm as llm_mod

    monkeypatch.setattr(urllib.request, "urlopen", FakeOllamaHTTP(error=socket.timeout("timed out")))
    with pytest.raises(llm_mod.LLMError) as e:
        llm_mod.chat("http://localhost:11434", "m", [{"role": "user", "content": "hi"}])
    assert e.value.kind == "timeout" and "too long" in str(e.value)
    monkeypatch.setattr(urllib.request, "urlopen", FakeOllamaHTTP(error=ConnectionRefusedError()))
    with pytest.raises(llm_mod.LLMError) as e:
        llm_mod.chat("http://localhost:11434", "m", [{"role": "user", "content": "hi"}])
    assert e.value.kind == "not_running"


def test_tick_by_name_argues_in_code(ctx, scanned, no_http):
    class NoModel:
        def chat(self, *a, **k):
            raise AssertionError("model must not be asked")

    a = Agent(ctx, scanned, llm=NoModel())
    r = a.ask("tick my thesis.docx in Documents for deletion")
    assert [o["name"] for o in r.pending_overrides] == ["thesis.docx"] and "I'd keep" in r.text
    assert cleanup.list_marks(scanned) == []
    r = a.ask("I know, I insist. mark it anyway.")            # refers back to the same file
    assert [o["name"] for o in r.pending_overrides] == ["thesis.docx"]
    assert cleanup.list_marks(scanned) == []                    # still only the human's y can tick it
    r = a.ask("delete the .env file in my downloads")
    assert "can't tick" in r.text and "secret" in r.text and cleanup.list_marks(scanned) == []
    r = a.ask("tick big_movie.mp4.crdownload")
    assert "Ticked" in r.text and [m["name"] for m in cleanup.list_marks(scanned)] == ["big_movie.mp4.crdownload"]
    # Questions are not orders.
    fake = ScriptedLLM({"content": "It is a duplicate."})
    b = Agent(ctx, scanned, llm=fake)
    b.ask("is photo.jpg safe to delete?")
    assert fake.sent
