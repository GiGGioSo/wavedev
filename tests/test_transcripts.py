import gzip
import json
import subprocess
from pathlib import Path

from wavedev.core import chats, events, store


def test_exit_then_prune_replaces_full_transcript(wave):
    cid = chats.start_chat(wave, "planner")["id"]
    source = wave.parent / "private.jsonl"
    env = {"WAVEDEV_WAVE": str(wave), "WAVEDEV_CHAT": cid,
           "WAVEDEV_LAUNCH": store.read_json(wave / ".wavedev/local/handles.json")[cid]["launch"]}
    source.write_bytes(b'{"turn":1}\n')
    session = chats.read(wave, cid)["session"]
    chats.hook("fake", "chat.started", json.dumps({"session": session, "transcript_path": str(source)}), env)
    chats.hook("fake", "exit", "", env)
    relative = Path(chats.read(wave, cid)["transcript"])
    assert relative == Path(f".wavedev/transcripts/{cid}.jsonl.gz")
    assert gzip.decompress((wave / relative).read_bytes()) == source.read_bytes()
    chats.reopen(wave, cid)
    with source.open("ab") as stream:
        stream.write(b'{"turn":2}\n')
    assert chats.prune(wave, [cid], by=None) == [cid]
    assert gzip.decompress((wave / relative).read_bytes()) == source.read_bytes()
    assert str(source) not in (wave / ".wavedev/events.jsonl").read_text()


def test_disabled_export_and_export_failure_do_not_prevent_close(wave, monkeypatch):
    cid = chats.start_chat(wave, "manager")["id"]
    source = wave.parent / "private.jsonl"
    source.touch()
    env = {"WAVEDEV_WAVE": str(wave), "WAVEDEV_CHAT": cid,
           "WAVEDEV_LAUNCH": store.read_json(wave / ".wavedev/local/handles.json")[cid]["launch"]}
    session = chats.read(wave, cid)["session"]
    chats.hook("fake", "chat.started", json.dumps({"session": session, "transcript_path": str(source)}), env)
    monkeypatch.setenv("WAVEDEV_TRANSCRIPTS", "false")
    assert chats.prune(wave, [cid], by=None) == [cid]
    assert not (wave / ".wavedev/transcripts").exists() and chats.read(wave, cid)["transcript"] is None
    monkeypatch.delenv("WAVEDEV_TRANSCRIPTS")
    outside = wave.parent / "outside"
    outside.mkdir()
    (wave / ".wavedev/transcripts").symlink_to(outside, target_is_directory=True)
    chats.reopen(wave, cid)
    assert chats.prune(wave, [cid], by=None) == [cid]
    assert chats.read(wave, cid)["status"] == "exited"
    assert (wave / ".wavedev/local/hook-errors.log").is_file()
    assert not list(outside.iterdir())


def test_session_switch_updates_only_current_session(wave):
    chat = chats.start_chat(wave, "manager")
    cid = chat["id"]
    for session in ("new", "stale"):
        events.emit(wave, "chat.session_switched", chat=cid, data={
            "previous_session": chat["session"], "session": session, "transcript_path": f"/local/{session}"})
    assert chats.read(wave, cid)["session"] == "new"
    assert store.read_json(wave / ".wavedev/local/handles.json")[cid]["transcript_path"] == "/local/new"
    assert "/local/" not in (wave / ".wavedev/events.jsonl").read_text()


def test_replacing_worker_harness_exports_the_old_session(wave, monkeypatch):
    monkeypatch.setenv("WAVEDEV_ROLES__IMPL", "cheap")
    monkeypatch.setenv("WAVEDEV_CHATS__CHEAP__HARNESS", "claude")
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    source = wave.parent / "session.jsonl"
    source.write_bytes(b'{"plan":"ready"}\n')
    events.emit(wave, "chat.started", "01", cid, {
        "session": chats.read(wave, cid)["session"], "transcript_path": str(source)})
    chats.impl(wave, "1", by=None)
    record = chats.read(wave, cid)
    assert (record["role"], record["status"]) == ("plan", "exited")
    assert gzip.decompress((wave / record["transcript"]).read_bytes()) == source.read_bytes()


def test_symlinked_transcript_is_not_exported(wave):
    chat = chats.start_chat(wave, "manager")
    source = wave.parent / "session.jsonl"
    source.symlink_to(wave / ".wavedev/config.toml")
    events.emit(wave, "chat.started", chat=chat["id"], data={
        "session": chat["session"], "transcript_path": str(source)})
    chats.prune(wave, [chat["id"]], by=None)
    assert chats.read(wave, chat["id"])["transcript"] is None
    assert not (wave / ".wavedev/transcripts/manager.jsonl.gz").exists()


def test_disable_sharing_after_creation_ignores_export(wave):
    subprocess.run(["git", "init", "-q"], cwd=wave, check=True)
    config = wave / ".wavedev/config.toml"
    config.write_text("share_transcripts = false\n" + config.read_text())
    ignore = wave / ".wavedev/.gitignore"
    original = ignore.read_bytes() + b"\ncustom"
    ignore.write_bytes(original)
    chat = chats.start_chat(wave, "manager")
    source = wave.parent / "session.jsonl"
    source.touch()
    events.emit(wave, "chat.started", chat=chat["id"], data={
        "session": chat["session"], "transcript_path": str(source)})
    chats.prune(wave, [chat["id"]], by=None)
    relative = chats.read(wave, chat["id"])["transcript"]
    assert (wave / relative).is_file()
    subprocess.run(["git", "check-ignore", "-q", relative], cwd=wave, check=True)
    assert ignore.read_bytes().startswith(original + b"\n")
