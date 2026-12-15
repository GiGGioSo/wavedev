import io
import json

import pytest

from wavedev.core import chats, guides, mcp


@pytest.mark.parametrize("role", ["planner", "manager", "plan", "impl"])
def test_mcp_exposes_and_enforces_chat_role(wave, role):
    worker = role in ("plan", "impl")
    (wave / "01_task.md").write_text(f"---\nplan: {str(role == 'plan').lower()}\n---\n")
    if worker:
        chat, = chats.start_guides(wave, ["01"], None)
    else:
        chat = chats.start_chat(wave, role)["id"]
    report = {"name": "report", "arguments": {"text": "## Summary\nOK.\n## Checks\nTested.\n"}}
    requests = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": report if worker else {"name": "status"}},
        {"id": 4, "method": "tools/call", "params": {"name": "start", "arguments": {"guides": ["02"]}} if worker else report},
    ]
    (wave / "02_other.md").touch()
    stdin = io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in requests))
    stdout = io.StringIO()
    mcp.serve(wave, chat, stdin, stdout)
    init, listed, success, refusal = map(json.loads, stdout.getvalue().splitlines())
    assert [m["id"] for m in (init, listed, success, refusal)] == [1, 2, 3, 4]
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert "tools" in init["result"]["capabilities"]
    names = {t["name"] for t in listed["result"]["tools"]}
    assert names == ({"report", "done"} if worker else {
        "status", "peek", "events", "question", "send", "start", "impl", "prune", "reopen",
        "config", "docs", "manager",
        "record_change", "why", "changes", "commit_propose", "commit", "commits",
        "review", "when", "triggers", "cancel_trigger", "set", "layout", "ask"})
    if not worker:
        schema = next(t["inputSchema"] for t in listed["result"]["tools"] if t["name"] == "when")
        assert "run" in schema["required"] and "sh" not in schema["properties"]
    assert not success["result"]["isError"] and success["result"]["content"][0]["type"] == "text"
    assert refusal["result"]["isError"]
    assert guides.load_state(wave, "02")["phase"] == "todo"
    assert (wave / "reports/01.md").exists() == worker


def test_malformed_frame_and_unknown_method_do_not_stop_server(tmp_path):
    stdin = io.StringIO('bad json\n{"jsonrpc":"2.0","id":1,"method":"bad/method"}\n'
                        '{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    stdout = io.StringIO()
    mcp.serve(tmp_path, "planner", stdin, stdout)
    parse, unknown, ping = map(json.loads, stdout.getvalue().splitlines())
    assert (parse["id"], parse["error"]["code"]) == (None, -32700)
    assert (unknown["id"], unknown["error"]["code"]) == (1, -32601)
    assert ping["id"] == 2 and ping["result"] == {}
