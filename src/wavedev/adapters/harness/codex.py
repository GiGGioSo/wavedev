import json
import os
import re
import shlex
import shutil
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile

from wavedev.core import WavedevError
from wavedev.core.chats import Chat, Launch
from wavedev.core.config import deep_merge

NAME = "codex"
CAPS = {"ask", "question_forms", "mcp"}
_MATCHERS = {"SessionStart": None, "UserPromptSubmit": None, "Stop": None, "Interrupt": None, "PermissionRequest": None,
             "PreToolUse": "^request_user_input$", "PostToolUse": "^(request_user_input|apply_patch)$"}


def _home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _contents(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _replace_hooks(path, original, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            json.dump(document, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            if _contents(path) != original:
                raise WavedevError(f"{path} changed during setup; retry with the updated hooks")
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def setup() -> str:
    path = (_home() / "hooks.json").resolve()
    original = _contents(path)
    try:
        document = json.loads(original) if original is not None else {}
    except (ValueError, UnicodeDecodeError) as exc:
        raise WavedevError(f"{path}: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(hooks := document.setdefault("hooks", {}), dict):
        raise WavedevError(f"{path}: expected an object containing hooks")
    changed = False
    for native, matcher in _MATCHERS.items():
        entries = hooks.setdefault(native, [])
        if not isinstance(entries, list):
            raise WavedevError(f"{path}: expected a list of {native} hook entries")
        command = shlex.join([sys.executable, "-I", "-m", "wavedev", "hook", NAME, native])
        entry = {"hooks": [{"type": "command", "command": '[ -z "$WAVEDEV_CHAT" ] || exec ' + command}]}
        if matcher:
            entry["matcher"] = matcher
        merged = []
        for group in entries:
            handlers = group["hooks"]
            foreign = [h for h in handlers if not (
                h.get("type") == "command" and h["command"].endswith(f" -m wavedev hook codex {native}")
            )]
            if foreign == handlers:
                merged.append(group)
            elif foreign:
                merged.append(group | {"hooks": foreign})
        merged.append(entry)
        if merged != entries:
            hooks[native] = merged
            changed = True
    if changed:
        _replace_hooks(path, original, document)
    return f"Review and trust the wavedev commands from {path} in Codex /hooks."


def doctor() -> list[str]:
    if not shutil.which(NAME):
        return [f"harness {NAME} not found on PATH: install it or pick another harness"]
    path = _home() / "hooks.json"
    try:
        hooks = json.loads(_contents(path) or b"{}").get("hooks", {})
        with (_home() / "config.toml").open("rb") as stream:
            state = tomllib.load(stream).get("hooks", {}).get("state", {})
    except FileNotFoundError:
        state = {}
    except (ValueError, UnicodeDecodeError, AttributeError, OSError) as exc:
        return [f"cannot read Codex hook config: {exc}"]
    # Codex keys trust by "<hooks.json path>:<snake_event>:<group>:<handler>".
    # shortcut: presence of trusted_hash only, so a stale (modified) trust passes; recompute Codex's hash if that bites.
    sources = {str(path), str(path.resolve())}
    missing, untrusted = [], []
    for native in _MATCHERS:
        label = re.sub(r"(?<!^)(?=[A-Z])", "_", native).lower()
        keys = [f"{source}:{label}:{g}:{h}" for source in sources
                for g, group in enumerate(hooks.get(native) or []) for h, handler in enumerate(group.get("hooks", []))
                if handler.get("command", "").endswith(f" -m wavedev hook codex {native}")]
        if not keys:
            missing.append(native)
        elif not any((state.get(key) or {}).get("trusted_hash") for key in keys):
            untrusted.append(native)
    if missing:
        return [f"wavedev hooks missing from {path} ({', '.join(missing)}): run wavedev setup codex"]
    if untrusted:
        return [f"wavedev hooks not trusted ({', '.join(untrusted)}): open codex and trust them in /hooks"]
    return []


def _overrides(config: dict, prefix: str = ""):
    for key, value in config.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise WavedevError(f"Invalid Codex config key: {key!r}")
        path = prefix + key
        if isinstance(value, dict):
            yield from _overrides(value, path + ".")
        else:
            yield path, value


def _config_args(user, overrides):
    for key, value in _overrides(deep_merge(user, overrides)):
        yield "-c"
        yield f"{key}={json.dumps(value, ensure_ascii=False)}"


def launch(chat: Chat, mode: str, prompt: str | None) -> Launch:
    if mode == "ask":
        if not chat.session:
            raise WavedevError(f"no Codex session for chat {chat.id}")
        model, _, effort = chat.model.partition(":")
        user = deep_merge(chat.settings.get("config", {}), {})
        user.pop("mcp_servers", None)
        overrides = {"sandbox_mode": "read-only", "approval_policy": "never"}
        if effort:
            overrides["model_reasoning_effort"] = effort
        argv = [NAME, "exec", "fork", "--ephemeral", "--ignore-user-config", "--disable", "apps",
                "--skip-git-repo-check", "-m", model, *_config_args(user, overrides), "--", chat.session]
        if prompt is not None:
            argv.append(prompt)
        return Launch(argv)

    argv = [NAME]
    if mode == "resume" and chat.session:
        argv += ["resume", chat.session]
    elif mode != "start":
        raise ValueError(f"unsupported Codex launch mode or missing session: {mode}")
    model, _, effort = chat.model.partition(":")
    # Hooks must inherit this chat's environment, not that of a shared server.
    argv += ["--no-daemon", "-m", model]
    # ask forks can outlast codex's 60s default MCP tool timeout.
    overrides = {"mcp_servers": {"wavedev": {"command": chat.mcp_argv[0], "args": chat.mcp_argv[1:],
                                             "tool_timeout_sec": 3600}}}
    if effort:
        overrides["model_reasoning_effort"] = effort
    if chat.settings.get("question_forms") is False:
        overrides["tools"] = {"experimental_request_user_input": {"enabled": False}}
    user = deep_merge(chat.settings.get("config", {}), {})
    if isinstance(user.get("mcp_servers"), dict):
        # The wavedev server entry is wiring; a user env there could inject WAVEDEV_* config.
        user["mcp_servers"] = {k: v for k, v in user["mcp_servers"].items() if k != "wavedev"}
    argv.extend(_config_args(user, overrides))
    for directory in chat.add_dirs:
        argv += ["--add-dir", directory]
    if prompt is not None:
        argv += ["--", prompt]
    return Launch(argv)


def translate(native: str, payload: dict, chat: Chat) -> list[dict]:
    if chat.session and payload.get("session_id") != chat.session:
        return []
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
        case "PostToolUse", "request_user_input":
            name = "chat.prompt"
        case ("Stop" | "Interrupt"), _:
            name = "chat.idle"
            if message := payload.get("last_assistant_message"):
                data = {"last_message": message}
        case "PermissionRequest", tool:
            name = "chat.waiting"
            data = {"kind": "permission", "question": tool_input.get("description") or tool_input.get("command") or tool}
        case "PreToolUse", "request_user_input":
            name = "chat.waiting"
            items = [{"q": item["question"], "options": [o["label"] for o in item.get("options") or []]}
                     for item in tool_input["questions"]]
            data = {"kind": "form", "question": {"items": items}}
        case "PostToolUse", "apply_patch":
            paths = re.findall(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", tool_input["command"], re.M)
            if not paths:
                return []
            name, data = "file.edited", {"paths": paths}
        case _:
            return []
    return [{"name": name, "data": data}]


def dismiss_keys() -> list[str]:
    return ["Escape"]


def own_session(env: Mapping) -> str | None:
    return env.get("CODEX_THREAD_ID") or None


def transcript(chat: Chat, transcript_path: str | None) -> Path | None:
    if transcript_path and (path := Path(transcript_path)).is_file():
        if chat.session and not path.name.endswith(f"-{chat.session}.jsonl"):
            return None
        return path
    if chat.session:
        suffix = f"-{chat.session}.jsonl"
        return next((p for p in (_home() / "sessions").rglob("rollout-*.jsonl")
                     if p.name.endswith(suffix) and p.is_file()), None)
    return None
