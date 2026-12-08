import json
import shlex
from pathlib import Path

from wavedev.core.chats import Chat, Launch

NAME = "claude"
CAPS = {"preset_session", "plan_mode", "question_forms", "mcp"}
_EDITS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_PRE = "AskUserQuestion|ExitPlanMode"
_MATCHERS = {"SessionStart": None, "UserPromptSubmit": None, "Stop": None, "Notification": None,
             "PreToolUse": _PRE, "PostToolUse": "|".join((_PRE, *_EDITS))}


def launch(chat: Chat, mode: str, prompt: str | None) -> Launch:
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

    hooks = {}
    for native, matcher in _MATCHERS.items():
        command = shlex.join([*chat.hook_argv, native])
        entry = {"hooks": [{"type": "command", "command": command}]}
        if matcher:
            entry["matcher"] = matcher
        hooks[native] = [entry]
    server = {"command": chat.mcp_argv[0], "args": chat.mcp_argv[1:]}
    return Launch(argv, files={"settings.json": json.dumps({"hooks": hooks}),
                               "mcp.json": json.dumps({"mcpServers": {"wavedev": server}})})


def translate(native: str, payload: dict, chat: Chat) -> list[dict]:
    data = {}
    tool_input = payload.get("tool_input", {})
    match native, payload.get("tool_name"):
        case "SessionStart", _:
            name = "chat.started"
            data = {"session": payload["session_id"], "transcript_path": payload.get("transcript_path")}
        case ("UserPromptSubmit", _) | ("PostToolUse", "AskUserQuestion"):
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
    return path if path and path.is_file() else None
