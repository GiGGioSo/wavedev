# wavedev Adapter Contracts (v1.0)

## Frontend Adapter (`adapters/frontend/<name>.py`)

```python
from pathlib import Path
from collections.abc import Mapping

NAME = "<name>"  # Also checked on PATH by `wavedev doctor` (unless NAME == "none")
CAPS = {"type", "respawn", "status", "layout", "focus"}  # Declare only supported caps

def open(session: str, chat_id: str, label: str, argv: list[str], cwd: Path) -> str | None: ...
def alive(handle: str) -> bool: ...
def capture(handle: str, lines: int) -> str: ...
def close(handle: str) -> None: ...
def own_handle(env: Mapping, pid: int) -> str | None: ...

# Required if "respawn" in CAPS:
def respawn(handle: str, argv: list[str], cwd: Path) -> str: ...

# Required if "type" in CAPS:
def type_text(handle: str, text: str, submit: bool = True) -> None: ...
def keys(handle: str, *keys: str) -> None: ...

# Required if "status" in CAPS:
def status(session: str, text: str) -> None: ...

# Required if "layout" in CAPS:
def layout(mode: str, handles: list[str]) -> None: ...  # mode in {"side", "stack", "tiled", "tabs"}

# Required if "focus" in CAPS:
def focus(handle: str) -> None: ...  # Bring the target pane to the foreground

# Optional:
def current_session(env: Mapping) -> str | None: ...  # Caller’s frontend session, if known
def same_pane(handle: str, env: Mapping) -> bool: ...  # Does the handle point to the caller’s pane?
def doctor() -> list[str]: ...  # Replaces the default `shutil.which(NAME)` check in `wavedev doctor`
```

**Frontend invariants:**
- `open()` returns an opaque string `handle` (stored in `.wavedev/local/handles.json`) or `None` if this frontend cannot spawn panes (`none` mode).
- `alive(handle)` returns `False` for dead, missing, or recycled panes (never raise on a dead pane).
- Stamp a launch token (e.g. pane option or env var) and validate it in `_owner()` so closing/typing never hits a reused pane ID after restart.
- `own_handle({}, 0)` must return `None` when not running inside a pane owned by this frontend.
- Raise `wavedev.core.WavedevError` on actionable CLI errors.

---

## Harness Adapter (`adapters/harness/<name>.py`)

```python
from collections.abc import Mapping
from pathlib import Path
from wavedev.core.chats import Chat, Launch

NAME = "<name>"  # Checked on PATH by `wavedev doctor`
CAPS = {"preset_session", "ask", "plan_mode", "question_forms", "plan_capture", "mcp"}  # Declare only supported caps

def launch(chat: Chat, mode: str, prompt: str | None) -> Launch: ...
def translate(native: str, payload: dict, chat: Chat) -> list[dict]: ...
def dismiss_keys() -> list[str]: ...
def own_session(env: Mapping) -> str | None: ...
def transcript(chat: Chat, transcript_path: str | None) -> Path | None: ...

# Optional:
def setup() -> str: ...          # Run by `wavedev setup <name>` (built-ins + ~/.config/wavedev/adapters only)
def doctor() -> list[str]: ...   # Replaces the default `shutil.which(NAME)` check in `wavedev doctor`
```

**`Chat` fields passed to `launch()` / `translate()` / `transcript()`:**
- `id`, `role` (`planner`/`manager`/`plan`/`impl`/`review`/`ask`), `guide` (`NN` or `None`), `phase` (`plan`/`impl`/`done` or `None`)
- `profile`, `settings` (the resolved `[chats.<profile>]` dict, including `config`, `question_forms`, `args`, `env`, `files`)
- `model` (`"<model>"` or `"<model>:<effort>"`), `session` (`str | None`), `cwd: Path`, `add_dirs: list[str]`
- `tools: list[str]`, `mcp_argv: list[str]`, `hook_argv: list[str]`, `wave: Path`
- `harness_settings: dict` (`[harness.<NAME>]` config table), `transcript_path: str | None`

**`Launch(argv, env={}, files={})`:**
- `files` maps relative filenames to file contents written under `.wavedev/local/run/<chat>/`; reference them in `argv` or `env` as `{files}/<name>`.
- `core/chats.py` automatically injects `WAVEDEV_WAVE`, `WAVEDEV_CHAT`, `settings.env`, `settings.args` (inserted before `--`), and wraps `argv` in `local/run/<chat>.sh` which calls `[*chat.hook_argv, "exit"]` on process exit.
- **Modes:**
  - `"start"`: start a new session (if `"preset_session"` in `CAPS`, `chat.session` is pre-assigned UUID).
  - `"resume"`: resume `chat.session` (raise `ValueError` if `chat.session` is missing; leave plan mode when `chat.phase == "impl"`).
  - `"ask"`: if `"ask"` in `CAPS`, launch a **read-only, non-mutating forked query** without wavedev hooks/MCP; otherwise raise `ValueError`.
- Merge `chat.settings.get("config", {})` using `wavedev.core.config.deep_merge` while preserving wavedev's hooks/tools.

**Shared events returned by `translate(native, payload, chat)`** (each item `{"name": "...", "data": {...}}`; return `[]` for unknown events):
- `chat.started` — `{"session": str, "transcript_path": str | None}`
- `chat.session_switched` — `{"previous_session": str, "session": str, "transcript_path": str | None}`
- `chat.prompt` — `{}`
- `chat.idle` — `{"last_message": str}` (optional)
- `chat.waiting` — `{"kind": "form" | "permission", "question": dict | str}`
- `plan.proposed` — `{"plan": str}` (optional)
- `plan.approved` — `{"plan": str}` (optional)
- `file.edited` — `{"paths": [str, ...]}`
- Optional adapter-namespaced events: `f"{NAME}.<Native>"`

---

## Contract Verification Snippet

Run this against your new adapter (replace `KIND` and `NAME`):

```python
import tempfile
from pathlib import Path
from wavedev.core.chats import Chat, Launch, load_adapter

wave = Path(tempfile.mkdtemp())
adapter = load_adapter("harness", "<name>", {}, wave)  # or "frontend"

# Harness check:
chat = Chat(id="01-a", role="impl", guide="01", phase="impl", profile="default", settings={},
            model="m", session="00000000-0000-0000-0000-000000000000", cwd=wave, add_dirs=[],
            tools=["report", "done"], mcp_argv=["wavedev", "mcp"],
            hook_argv=["wavedev", "hook", adapter.NAME], wave=wave)
assert isinstance(adapter.launch(chat, "start", "hello"), Launch)
assert adapter.translate("NoSuchNative", {}, chat) == []
assert adapter.own_session({}) is None
assert adapter.dismiss_keys()
chat.session = None
try:
    adapter.launch(chat, "resume", None)
    raise AssertionError("resume without session must raise ValueError")
except ValueError:
    pass
print("harness contract ok:", adapter.NAME, sorted(adapter.CAPS))
```
