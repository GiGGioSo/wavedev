import json
import shlex
from pathlib import Path

from wavedev.core import WavedevError
from wavedev.core.chats import Chat, Launch
from wavedev.core.config import deep_merge

NAME = "claude"
CAPS = {"preset_session", "ask", "plan_mode", "question_forms", "mcp"}
_EDITS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_PRE = "AskUserQuestion|ExitPlanMode"
_MATCHERS = {"SessionStart": None, "UserPromptSubmit": None, "Stop": None, "Notification": None,
             "PreToolUse": _PRE, "PostToolUse": "|".join((_PRE, *_EDITS))}


def launch(chat: Chat, mode: str, prompt: str | None) -> Launch:
    if mode == "ask":
        if not chat.session:
            raise WavedevError(f"no Claude session for chat {chat.id}")
        model, _, effort = chat.model.partition(":")
        argv = [NAME, "-p", "--resume", chat.session, "--fork-session", "--no-session-persistence", "--model", model]
        if effort:
            argv += ["--effort", effort]
        argv += ["--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob",
                 "--permission-mode", "dontAsk", "--strict-mcp-config"]
        settings = deep_merge(chat.settings.get("config", {}), {"disableAllHooks": True})
        settings.pop("mcpServers", None)
        settings.pop("hooks", None)
        argv += ["--settings", "{files}/settings.json"]
        files = {"settings.json": json.dumps(settings, allow_nan=False)}
        for directory in chat.add_dirs:
            argv += ["--add-dir", directory]
        if prompt is not None:
            argv += ["--", prompt]
        return Launch(argv, files=files)

    if mode not in ("start", "resume"):
        raise ValueError(f"unsupported Claude launch mode: {mode}")
    if not chat.session:
        raise ValueError("Claude requires a session id")
    model, _, effort = chat.model.partition(":")
    argv = [NAME, "--resume" if mode == "resume" else "--session-id", chat.session,
            "--model", model, "--settings", "{files}/settings.json", "--mcp-config", "{files}/mcp.json"]
    if effort:
        argv += ["--effort", effort]
    if mode == "resume" and chat.phase == "impl":
        argv += ["--permission-mode", "default"]
    elif chat.role == "plan" and (mode == "start" or chat.phase == "plan"):
        argv += ["--permission-mode", "plan"]
    if chat.settings.get("question_forms") is False:
        argv += ["--disallowedTools", "AskUserQuestion"]
    for directory in chat.add_dirs:
        argv += ["--add-dir", directory]
    if prompt is not None:
        argv += ["--", prompt]

    settings = deep_merge(chat.settings.get("config", {}), {})
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict) or not all(isinstance(entries, list) for entries in hooks.values()):
        raise WavedevError("Claude config.hooks must be a table of lists")
    settings["hooks"] = hooks.copy()
    settings.pop("disableAllHooks", None)
    for native, matcher in _MATCHERS.items():
        command = shlex.join([*chat.hook_argv, native])
        entry = {"hooks": [{"type": "command", "command": command}]}
        if matcher:
            entry["matcher"] = matcher
        settings["hooks"][native] = [*hooks.get(native, []), entry]
    server = {"command": chat.mcp_argv[0], "args": chat.mcp_argv[1:]}
    return Launch(argv, files={"settings.json": json.dumps(settings, allow_nan=False),
                               "mcp.json": json.dumps({"mcpServers": {"wavedev": server}})})


def translate(native: str, payload: dict, chat: Chat) -> list[dict]:
    data = {}
    tool_input = payload.get("tool_input", {})
    match native, payload.get("tool_name"):
        case "SessionStart", _:
            name = "chat.started"
            data = {"session": payload["session_id"], "transcript_path": payload.get("transcript_path")}
        case "UserPromptSubmit", _:
            name = "chat.prompt"
            if isinstance(prompt := payload.get("prompt"), str):
                data = {"prompt": prompt}
        case "PostToolUse", "AskUserQuestion":
            name = "chat.prompt"
        case "Stop", _:
            name = "chat.idle"
            if message := payload.get("last_assistant_message"):
                data = {"last_message": message}
        case "Notification", _ if payload.get("notification_type") == "permission_prompt":
            name = "chat.waiting"
            data = {"kind": "permission", "question": payload["message"]}
        case "PreToolUse", "AskUserQuestion":
            name = "chat.waiting"
            items = [{"q": item["question"], "options": [o["label"] for o in item["options"]]}
                     for item in tool_input["questions"]]
            data = {"kind": "form", "question": {"items": items}}
        case ("PreToolUse" | "PostToolUse"), "ExitPlanMode":
            name = "plan.proposed" if native == "PreToolUse" else "plan.approved"
            if plan := tool_input.get("plan"):
                data = {"plan": plan}
        case "PostToolUse", tool if tool in _EDITS:
            name = "file.edited"
            data = {"paths": [tool_input["notebook_path" if tool == "NotebookEdit" else "file_path"]]}
        case _:
            return []
    return [{"name": name, "data": data}]


def dismiss_keys() -> list[str]:
    return ["Escape"]


def own_session(env):
    return env.get("CLAUDE_CODE_SESSION_ID") or None


def transcript(chat, transcript_path):
    path = Path(transcript_path) if transcript_path else None
    if path and chat.session and path.name != f"{chat.session}.jsonl":
        return None
    return path if path and path.is_file() else None
