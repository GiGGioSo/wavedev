import json
import os
import shutil
import subprocess
import sys
from importlib.resources import files

import pytest

from wavedev.adapters.harness import omp
from wavedev.core import WavedevError
from wavedev.core.chats import Chat


@pytest.fixture
def chat(tmp_path):
    return Chat(id="01-a", role="plan", guide="01", phase="plan", profile="default", settings={},
                model="gpt-5.4:low", session=None, cwd=tmp_path, add_dirs=["/other project"],
                tools=["report", "done"], mcp_argv=[], hook_argv=["/my env/python", "-P", "-m", "wavedev", "hook", "omp"],
                wave=tmp_path, harness_settings={"providers": {"gpt": ["openai", "openai-codex"]}})


def test_start(chat):
    launch = omp.launch(chat, "start", "--literal prompt")
    argv = launch.argv
    extension = files("wavedev") / "data" / "omp" / "wavedev.ts"
    assert extension.is_file() and argv[:3] == ["omp", "-e", str(extension)]
    for flag, value in {"--model": "gpt-5.4", "--thinking": "low", "--plan": "gpt-5.4:low",
                        "--add-dir": "/other project"}.items():
        assert argv[argv.index(flag) + 1] == value
    config = json.loads(launch.files[argv[argv.index("--config") + 1].removeprefix("{files}/")])
    assert config["plan"]["defaultOnStartup"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]
    assert "ask" not in config and "--resume" not in argv
    assert argv[-2:] == ["--", "--literal prompt"]
    assert json.loads(launch.env["WAVEDEV_ARGV"]) == chat.hook_argv[:-2]


@pytest.mark.parametrize("local", [False, True])
def test_resume(chat, local):
    chat.phase = "impl"
    chat.session = "original-session"
    chat.transcript_path = str(chat.cwd / "a session.jsonl") if local else None
    chat.settings["question_forms"] = False
    chat.settings["config"] = {"prewalk": True, "autoResume": True, "modelProviderOrder": ["other"],
                               "plan": {"enabled": True, "defaultOnStartup": True, "custom": 1},
                               "ask": {"enabled": True}}
    launch = omp.launch(chat, "resume", None)
    argv = launch.argv
    assert argv[argv.index("--resume") + 1] == (chat.transcript_path or chat.session)
    config = json.loads(launch.files["omp.yml"])
    assert not config["ask"]["enabled"] and "--tools" not in argv
    assert "--plan" not in argv and not config["plan"]["enabled"]
    assert config["prewalk"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]
    assert config["plan"]["custom"] == 1 and not config["plan"]["defaultOnStartup"]


def test_ask(chat):
    source = chat.cwd / "original session.jsonl"
    source.write_text('{"type":"session","id":"original"}\n')
    chat.transcript_path = str(source)
    chat.settings["config"] = {"autoResume": True, "prewalk": True}
    launch = omp.launch(chat, "ask", "--question")
    argv = launch.argv
    assert argv[:6] == ["omp", "-p", "--resume", "{files}/session.jsonl", "--session-dir", "{files}"]
    assert launch.files["session.jsonl"] == source.read_text()
    assert "--no-tools" in argv and argv[argv.index("--tools") + 1] == "read,grep,glob"
    assert "-e" not in argv and "WAVEDEV_ARGV" not in launch.env
    assert argv[-2:] == ["--", "--question"]
    config = json.loads(launch.files["omp.yml"])
    assert config["prewalk"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]


def test_missing_session(chat):
    with pytest.raises(ValueError):
        omp.launch(chat, "resume", None)
    chat.session = "original-session"
    chat.transcript_path = str(chat.cwd / "missing.jsonl")
    with pytest.raises(WavedevError):
        omp.launch(chat, "ask", "question")


@pytest.mark.parametrize(("native", "payload", "name", "data"), [
    ("session_start", {"session": "sid", "transcript_path": "/tmp/s.jsonl"}, "chat.started",
     {"session": "sid", "transcript_path": "/tmp/s.jsonl"}),
    ("session_switch", {"previous_session": "plan", "session": "impl", "transcript_path": "/tmp/i.jsonl"},
     "chat.session_switched", {"previous_session": "plan", "session": "impl", "transcript_path": "/tmp/i.jsonl"}),
    ("agent_end", {"last_message": "OK"}, "chat.idle", {"last_message": "OK"}),
    ("tool_execution_start", {"toolName": "ask", "html": "<form>Color?</form>"}, "chat.waiting",
     {"kind": "form", "question": "<form>Color?</form>"}),
    ("tool_execution_end", {"toolName": "ask", "text": "Which?"}, "chat.prompt", {}),
    ("tool_approval_requested", {"question": "Allow?"}, "chat.waiting", {"kind": "permission", "question": "Allow?"}),
    ("tool_approval_resolved", {"text": "Allow?"}, "chat.prompt", {}),
    ("plan_review_requested", {"planContent": "the plan"}, "plan.proposed", {"plan": "the plan"}),
    *(("plan_review_resolved", {"choice": c, "planContent": "the plan"}, "plan.approved", {"plan": "the plan"})
      for c in ("execute", "compact", "keep")),
    ("plan_review_resolved", {"choice": "save"}, "chat.idle", {}),
    ("plan_review_resolved", {}, "chat.idle", {}), ("plan_review_resolved", {"choice": "refine"}, "chat.prompt", {}),
    *(("tool_execution_end", {"toolName": t, "paths": ["a", "b"]}, "file.edited", {"paths": ["a", "b"]})
      for t in ("edit", "write")),
    ("tool_execution_end", {"toolName": "read"}, None, {}), ("unknown", {}, None, {}),
])
def test_translate(chat, native, payload, name, data):
    assert omp.translate(native, payload, chat) == ([{"name": name, "data": data}] if name else [])


def test_input_submit_and_agent_start_produce_one_prompt(chat):
    text = "Please continue.\nThen report."
    events = omp.translate("input", {"text": text}, chat) + omp.translate("agent_start", {}, chat)
    assert events == [{"name": "chat.prompt", "data": {"prompt": text}}]


def test_own_session_transcript(chat, monkeypatch):
    source = chat.cwd / "custom-session-dir" / "current.jsonl"
    monkeypatch.setenv("PI_SESSION_ID", "current")
    monkeypatch.setenv("PI_SESSION_FILE", str(source))
    assert omp.own_session({}) is None and omp.own_session({"PI_SESSION_ID": "current"}) == "current"
    chat.session = "another"
    assert omp.transcript(chat, None) is None
    assert omp.transcript(chat, str(source)) == source
    chat.session = "current"
    assert omp.transcript(chat, None) == source


@pytest.fixture
def revision_bridge(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("native extension tests require Node with TypeScript stripping")
    version = subprocess.check_output([node, "--version"], text=True).strip().lstrip("v")
    major, minor = map(int, version.split(".")[:2])
    if (major, minor) < (22, 18) or major == 23 and minor < 6:
        pytest.skip("native extension tests require Node with TypeScript stripping")
    cli = """
import json, sys
if sys.argv[2:] == ["tool", "--list"]:
    print("[]")
else:
    with open(sys.argv[1], "a", encoding="utf-8") as log:
        print(json.dumps([sys.argv[4], json.load(sys.stdin)]), file=log)
"""
    hooks = tmp_path / "hooks.jsonl"
    env = os.environ | {
        "WAVEDEV_CHAT": "01-a", "WAVEDEV_WAVE": str(tmp_path), "WAVEDEV_LAUNCH": "launch",
        "WAVEDEV_ARGV": json.dumps([sys.executable, "-c", cli, str(hooks)]),
    }
    extension = files("wavedev") / "data" / "omp" / "wavedev.ts"

    def run(script):
        result = subprocess.run(
            [node, "--input-type=module", "-", str(extension), str(hooks)],
            text=True, input=_REVISION_HOST + script, env=env, capture_output=True, timeout=5,
        )
        assert result.returncode == 0, result.stderr

    return run


_REVISION_HOST = r"""
import assert from "node:assert/strict";
import { existsSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const wavedev = (await import(pathToFileURL(process.argv[2]))).default;
const directory = join(process.env.WAVEDEV_WAVE, ".wavedev", "local", "run", "01-a");
mkdirSync(directory, {recursive: true});
const mailbox = join(directory, "plan-revision.json");
const receipt = request => join(directory, `plan-revision-${request.request_id}.receipt`);
const feedback = "Plan revision feedback:\n\n/Rename this heading";
const hooks = new Map(), intervals = new Map(), calls = [];
let clock = 1000, session = "session", pending, sequence = 0;
Date.now = () => clock;
const ctx = {
    agent: {kind: "main"},
    sessionManager: {getSessionId: () => session, getSessionFile: () => "transcript"},
    getPendingPlanReview: () => pending,
    resolvePlanReview: (...args) => { calls.push(args); return true; },
    setInterval: (fn, delay) => {
        assert.equal(delay, 100);
        const timer = Symbol();
        intervals.set(timer, fn);
        return timer;
    },
    setTimeout: () => Symbol(),
    clearTimer: timer => intervals.delete(timer),
};
wavedev({on: (name, fn) => hooks.set(name, fn)});
const emit = (type, data = {}) => hooks.get(type)?.({type, ...data}, ctx);
const open = (id = "review-a") => {
    pending = {reviewId: id, sessionId: session, planContent: `Plan ${id}`};
    emit("plan_review_requested", pending);
    clock += 5;
};
const tick = () => {
    clock += 100;
    for (const fn of [...intervals.values()]) fn();
};
const request = (overrides = {}) => {
    const data = {
        launch: "launch", session, request_id: (++sequence).toString(16).padStart(32, "0"),
        feedback, created_at_ms: clock, expires_at_ms: clock + 1000, ...overrides,
    };
    writeFileSync(mailbox, JSON.stringify(data));
    return data;
};
const resolved = (overrides = {}) =>
    emit("plan_review_resolved", {reviewId: "review-a", sessionId: session, choice: "refine", by: "extension",
                                  ...overrides});
const message = (content, role = "user") => emit("message_start", {message: {role, content}});
await emit("session_start");
"""


@pytest.mark.parametrize("resolution_first", [False, True])
def test_revision_receipt_requires_entire_native_submission(revision_bridge, resolution_first):
    first, second = ('resolved();', 'message(feedback);') if resolution_first else (
        'message([{type: "text", text: feedback.slice(0, 4)}, {type: "text", text: feedback.slice(4)}]);',
        'resolved();',
    )
    revision_bridge(f"""
open();
const sent = request();
tick();
assert.deepEqual(calls, [["review-a", "refine", {{feedback}}]]);
message(feedback, "assistant");
message(feedback.slice(1));
resolved({{reviewId: "other-review"}});
resolved({{sessionId: "other-session"}});
{first}
assert.equal(existsSync(receipt(sent)), false);
{second}
assert.equal(readFileSync(receipt(sent), "utf8"), sent.request_id);
const ordinaryHooks = readFileSync(process.argv[3], "utf8").trim().split("\\n").map(line => JSON.parse(line));
assert.deepEqual(ordinaryHooks.filter(([event]) => event === "plan_review_requested"),
    [["plan_review_requested", {{planContent: "Plan review-a"}}]]);
assert.deepEqual(ordinaryHooks.at(-1), ["plan_review_resolved", {{choice: "refine"}}]);
open("review-b");
request({{request_id: sent.request_id}});
tick();
assert.equal(calls.length, 1);
""")


def test_revision_never_refines_an_unrelated_review(revision_bridge):
    revision_bridge("""
open();
for (const invalid of [{launch: "old"}, {session: "other"}, {expires_at_ms: clock - 1}]) {
    request(invalid);
    tick();
}
const old = request();
clock += 10;
open("review-b");
tick();
assert.equal(calls.length, 0);
const fresh = request();
const linkTarget = join(directory, "target");
writeFileSync(linkTarget, readFileSync(mailbox));
rmSync(mailbox);
symlinkSync(linkTarget, mailbox);
tick();
assert.equal(calls.length, 0);
rmSync(mailbox);
request(fresh);
pending = {...pending, reviewId: "different-native-review"};
tick();
assert.equal(calls.length, 0);
assert.equal(existsSync(receipt(old)) || existsSync(receipt(fresh)), false);

open("review-c");
request();
pending = {...pending, sessionId: "different-native-session"};
tick();
assert.equal(calls.length, 0);
""")


@pytest.mark.parametrize("invalidate", ["local", "expired", "removed", "replaced", "switch", "shutdown"])
def test_revision_does_not_acknowledge_invalidated_submission(revision_bridge, invalidate):
    action = {
        "local": 'resolved({by: "local"});',
        "expired": 'clock = sent.expires_at_ms;',
        "removed": 'rmSync(mailbox);',
        "replaced": 'request();',
        "switch": 'session = "new"; emit("session_switch"); session = "session";',
        "shutdown": 'emit("session_shutdown");',
    }[invalidate]
    revision_bridge(f"""
open();
const sent = request();
tick();
assert.equal(calls.length, 1);
{action}
resolved();
message(feedback);
assert.equal(existsSync(receipt(sent)), false);
""")
