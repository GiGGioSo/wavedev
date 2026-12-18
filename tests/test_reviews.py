import json
import subprocess

import pytest

from wavedev.core import WavedevError, chats, git, guides, history, reviews, store, tools
from wavedev.core.wave import status_text


def worker(wave, gid, settings="code_changes: false"):
    (wave / f"{gid}_guide.md").write_text(f"---\nplan: false\n{settings}\n---\nOriginal requirement {gid}\n")
    cid, = chats.start_guides(wave, [gid], None)
    guides.write_report(wave, gid, f"## Summary\nResult {gid}\n## Checks\nVerified.\n")
    return cid


def test_refuses_missing_dropped_or_incomplete_guide_before_launch(wave):
    worker(wave, "01")
    tools.call(wave, "done", {}, "01-a")
    (wave / "02_pending.md").touch()
    (wave / "03_dropped.md").write_text("---\nstatus: dropped\n---\n")
    with pytest.raises(WavedevError, match="dropped"):
        reviews.start(wave, ["03"], "none", None)
    for gid, reason in [("02", "not done"), ("04", "unknown")]:
        with pytest.raises(WavedevError, match=reason):
            reviews.start(wave, ["01", gid], "none", None)
    assert guides.load_state(wave, "01")["reviews"] == []
    assert not list((wave / ".wavedev/reviews").glob("R*"))
    assert not list((wave / ".wavedev/chats").glob("R*"))


def test_review_uses_guide_model_and_rejects_conflicting_batch(wave):
    for gid in ("01", "02"):
        tools.call(wave, "done", {}, worker(wave, gid))
    guides.set_setting(wave, "01", "roles.review.model", "review-model", None)
    rid = reviews.start(wave, ["01"], "none", None)
    assert chats.read(wave, rid)["model"] == "review-model"
    with pytest.raises(WavedevError, match="conflicting review settings"):
        reviews.start(wave, ["01", "02"], "none", None)
    assert not guides.load_state(wave, "02")["reviews"]


def test_review_rejects_conflicting_guide_prompts(wave):
    settings = """code_changes: false
role_overrides:
  review:
    include: ["extra review rule"]"""
    tools.call(wave, "done", {}, worker(wave, "01"))
    tools.call(wave, "done", {}, worker(wave, "02", settings))
    with pytest.raises(WavedevError, match="conflicting review settings"):
        reviews.start(wave, ["01", "02"], "none", None)
    rid = reviews.start(wave, ["02"], "none", None)
    assert "extra review rule" in (wave / f".wavedev/local/run/{rid}.sh").read_text()


def test_combines_only_claimed_commits_and_saved_patches_using_done_versions(wave):
    repo = git.repo(wave)
    first, second = worker(wave, "01"), worker(wave, "02")
    (repo / "shared").write_text("shared change\n")
    git.run(repo, "add", "shared")
    git.run(repo, "commit", "-qm", "shared")
    tools.call(wave, "done", {}, first)
    tools.call(wave, "commits", {"guide": "02", "add": [git.head(repo)]}, None)
    tools.call(wave, "done", {}, second)
    (repo / "other").write_text("unclaimed change\n")
    git.run(repo, "add", "other")
    git.run(repo, "commit", "-qm", "unclaimed")
    for gid in ("03", "04"):
        worker(wave, gid, "commit: {instruct: false}")
    (repo / "untracked").write_bytes(b"non-utf8-\xff\n")
    for gid in ("03", "04"):
        tools.call(wave, "done", {}, gid + "-a")
    (repo / "untracked").unlink()
    old = wave / "01_guide.md"
    old.rename(wave / "01_renamed.md")
    (wave / "01_renamed.md").write_text("Changed requirement\n")
    guides.write_report(wave, "01", "## Summary\nChanged result\n## Checks\nUpdated.\n")
    gids = ["01", "02", "03", "04"]
    rid = reviews.start(wave, gids, "none", "manager")
    record = store.read_json(wave / f".wavedev/reviews/{rid}.json")
    assert record["versions"] == {gid: guides.load_state(wave, gid)["seen"]["done"] for gid in gids}
    assert all(guides.load_state(wave, gid)["reviews"] == [rid] for gid in gids)
    assert chats.read(wave, rid)["role"] == "review"
    script = (wave / f".wavedev/local/run/{rid}.sh").read_text()
    assert all(f"Original requirement {gid}" in script and f"Result {gid}" in script for gid in gids)
    assert "Changed requirement" not in script and "Changed result" not in script
    diff = (wave / f".wavedev/reviews/{rid}.diff").read_bytes()
    assert diff.count(b"+shared change") == diff.count(b"+non-utf8-\xff") == 1
    assert b"unclaimed change" not in diff


def test_validates_snapshots_and_routes_only_nonempty_guide_sections(wave, fake_frontend, ready_chat):
    gids = ["01", "02"]
    for gid in gids:
        tools.call(wave, "done", {}, worker(wave, gid))
    manager = chats.start_chat(wave, "manager")["id"]
    rid = tools.call(wave, "review", {"guides": gids, "route": "each"}, manager)
    path = wave / f"findings/{rid}.md"
    headers = "## 02\n## unrelated\n"
    for invalid in [headers, "## 01\n" + headers + "## 01\n", "## 01\n## 03\n" + headers,
                    "intro\n## 01\n" + headers, "## 01\n## 02\n"]:
        with pytest.raises(WavedevError):
            reviews.finish(wave, rid, invalid)
    assert not path.exists()
    with pytest.raises(WavedevError):
        reviews.send(wave, "01", rid, None)
    old_handle = chats.handle(wave, "01-a")
    chats.prune(wave, ["01-a"], None)
    text = ("## 01\n- First defect\n  continuation\n```\n## unrelated\n- quoted text\n```\n"
            "- Second defect\n## 02\n\n## unrelated\n- Manager only\n")
    with pytest.raises(WavedevError):
        tools.call(wave, "findings", {"text": text}, manager)
    result = json.loads(tools.call(wave, "findings", {"text": text}, rid))
    assert result["counts"] == {"01": 2, "02": 0, "unrelated": 1}
    assert result["status"] == "done" and result["done"]
    assert result["findings"] == str(path)
    assert path.read_text() == text
    assert subprocess.check_output(["git", "--git-dir", str(wave / ".wavedev/history.git"), "show",
                                    f"{history.head(wave)}:findings/{rid}.md"], text=True) == text
    assert chats.handle(wave, "01-a") != old_handle and chats.read(wave, "01-a")["status"] == "working"
    prompt = (wave / ".wavedev/local/run/01-a.sh").read_text()
    assert "First defect" in prompt and "Second defect" in prompt and "Manager only" not in prompt
    assert [guides.load_state(wave, gid)["phase"] for gid in gids] == ["impl", "done"]
    reviewer_pane = chats.handle(wave, rid)
    status = status_text(wave)
    assert f"review done: {rid}" in status and f"findings/{rid}.md" in status
    assert fake_frontend()["panes"][chats.handle(wave, manager)]["typed"] == []
    assert any("review.done" in notice and str(path) in notice for notice in fake_frontend()["status"])
    assert set(chats.prune(wave, None, manager)) == {"02-a", rid}
    assert not fake_frontend()["panes"][reviewer_pane]["alive"]
    assert f"review done: {rid}" not in status_text(wave)
    rows = store.read_jsonl(wave / ".wavedev/events.jsonl")
    lifecycle = [r for r in rows if r["name"] in ("review.started", "review.done", "findings.sent")]
    assert [(r["name"], r["chat"]) for r in lifecycle] == [("review.started", rid), ("review.done", rid),
                                                          ("findings.sent", "01-a")]
    assert lifecycle[1]["data"]["counts"] == result["counts"]
    with pytest.raises(WavedevError):
        reviews.finish(wave, rid, "## 01\n" + headers)
    with pytest.raises(WavedevError):
        reviews.send(wave, "02", rid, None)
    path.write_text("## 01\nChanged after review\n" + headers)
    ready_chat("01-a")
    assert tools.call(wave, "send", {"target": "01-a", "findings": rid}, manager) == "01-a"
    delivered = fake_frontend()["panes"][chats.handle(wave, "01-a")]["typed"][-1]
    assert "First defect" in delivered and "Manager only" not in delivered


def test_prune_reconciles_finished_reviewer_with_dead_pane(wave):
    guides.finish(wave, "01", worker(wave, "01"))
    rid = reviews.start(wave, ["01"], "none", None)
    reviews.finish(wave, rid, "## 01\n## unrelated\n")
    frontend = chats.load_adapter("frontend", "fake", guides.settings(wave, None), wave)
    frontend.close(chats.handle(wave, rid))

    assert f"review done: {rid}" in status_text(wave)
    chats.prune(wave, [rid], None)
    assert chats.read(wave, rid)["status"] == "exited"
    assert chats.handle(wave, rid) is None
    assert f"review done: {rid}" not in status_text(wave)
    chats.prune(wave, [rid], None)
    ended = [row for row in store.read_jsonl(wave / ".wavedev/events.jsonl")
             if row["chat"] == rid and row["name"] == "chat.ended"]
    assert len(ended) == 1


def test_one_undeliverable_section_does_not_block_others(wave, fake_frontend, ready_chat):
    for gid in ("01", "02"):
        cid = worker(wave, gid)
        tools.call(wave, "done", {}, cid)
        ready_chat(cid)
    rid = reviews.start(wave, ["01", "02"], "each", None)
    (wave / "01_guide.md").write_text("---\nstatus: dropped\n---\n")
    result = reviews.finish(wave, rid, "## 01\n- Blocked\n## 02\n- Still delivered\n## unrelated\n")
    assert set(result["delivery_errors"]) == {"01"}
    assert guides.load_state(wave, "01")["phase"] == "done"
    assert guides.load_state(wave, "02")["phase"] == "impl"
    delivered = fake_frontend()["panes"][chats.handle(wave, "02-a")]["typed"][-1]
    assert "Still delivered" in delivered and "Blocked" not in delivered
