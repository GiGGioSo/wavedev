import json
import os
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path

from wavedev.core import WavedevError
from wavedev.core.chats import Chat, Launch
from wavedev.core.config import deep_merge

NAME = "omp"
CAPS = {"ask", "plan_mode", "question_forms", "plan_capture", "busy_prompt", "revise_plan"}


def launch(chat: Chat, mode: str, prompt: str | None) -> Launch:
    if mode not in ("start", "resume", "ask") or (mode == "resume" and not chat.session):
        raise ValueError(f"cannot {mode} omp chat with session {chat.session!r}")
    model, _, effort = chat.model.partition(":")
    config = {"autoResume": False}
    env = {}
    launch_files = {}
    plan = chat.role == "plan" and (mode == "start" or (mode == "resume" and chat.phase == "plan"))
    if mode == "ask":
        path = transcript(chat, chat.transcript_path)
        if not path or not path.is_file():
            raise WavedevError(f"no omp session file for chat {chat.id}")
        launch_files["session.jsonl"] = path.read_text(encoding="utf-8")
        argv = [NAME, "-p", "--resume", "{files}/session.jsonl", "--session-dir", "{files}",
                "--config", "{files}/omp.yml", "--no-tools", "--tools", "read,grep,glob", "--no-title", "--model", model]
    else:
        extension = files("wavedev") / "data" / "omp" / "wavedev.ts"
        argv = [NAME, "-e", str(extension), "--config", "{files}/omp.yml", "--model", model]
        env["WAVEDEV_ARGV"] = json.dumps(chat.hook_argv[:-2])
        config["plan"] = {"defaultOnStartup": plan}
        if plan:
            config["plan"]["enabled"] = True
        elif chat.phase == "impl":
            config["plan"]["enabled"] = False
    providers = chat.harness_settings.get("providers", {})
    family = max((key for key in providers if model.startswith(key)), key=len, default=None)
    if family:
        config["modelProviderOrder"] = providers[family]
    if effort:
        argv += ["--thinking", effort]
    if plan:
        argv += ["--plan", chat.model]
    if mode == "resume":
        argv += ["--resume", chat.transcript_path or chat.session]
    for directory in chat.add_dirs:
        argv += ["--add-dir", directory]
    if mode != "ask" and chat.settings.get("question_forms") is False:
        config["ask"] = {"enabled": False}
    if prompt is not None:
        argv += ["--", prompt]
    config = deep_merge(chat.settings.get("config", {}), config)
    launch_files["omp.yml"] = json.dumps(config, allow_nan=False)
    return Launch(argv, env, launch_files)


def translate(native: str, payload: dict, chat: Chat) -> list[dict]:
    data = {}
    match native:
        case "session_start":
            name = "chat.started"
            data = {"session": payload["session"], "transcript_path": payload.get("transcript_path")}
        case "session_switch":
            name = "chat.session_switched"
            data = {"previous_session": payload["previous_session"], "session": payload["session"],
                    "transcript_path": payload.get("transcript_path")}
        case "input":
            name, data = "chat.prompt", {"prompt": payload["text"]}
        case "tool_approval_resolved":
            name = "chat.prompt"
        case "agent_end":
            name = "chat.idle"
            if message := payload.get("last_message"):
                data = {"last_message": message}
        case "tool_execution_start" if payload.get("toolName") == "ask":
            name = "chat.waiting"
            data = {"kind": "form", "question": payload["html"]}
        case "tool_approval_requested":
            name = "chat.waiting"
            data = {"kind": "permission", "question": payload["question"]}
        case "tool_execution_end" if payload.get("toolName") == "ask":
            name = "chat.prompt"
        case "tool_execution_end" if payload.get("toolName") in ("edit", "write") and payload.get("paths"):
            name = "file.edited"
            data = {"paths": payload["paths"]}
        case "plan_review_requested":
            name = "plan.proposed"
            data = {"plan": payload["planContent"]}
        case "plan_review_resolved" if payload.get("choice") in ("execute", "compact", "keep"):
            name = "plan.approved"
            if plan := payload.get("planContent"):
                data = {"plan": plan}
        case "plan_review_resolved":
            name = "chat.prompt" if payload.get("choice") == "refine" else "chat.idle"
        case _:
            return []
    return [{"name": name, "data": data}]


def own_session(env: Mapping) -> str | None:
    return env.get("PI_SESSION_ID") or None


def transcript(chat: Chat, transcript_path: str | None) -> Path | None:
    if not transcript_path and chat.session and chat.session == own_session(os.environ):
        transcript_path = os.environ.get("PI_SESSION_FILE")
    return Path(transcript_path) if transcript_path else None


def dismiss_keys() -> list[str]:
    return ["Escape"]
