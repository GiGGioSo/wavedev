import os
import tomllib
from collections.abc import Mapping
from functools import cache
from importlib.resources import files
from pathlib import Path

from . import WavedevError
from .migrate import load_config
from .store import wavedev_dir

# Identity and runner/launch context, never config keys.
_NOT_CONFIG = {"WAVEDEV_WAVE", "WAVEDEV_CHAT", "WAVEDEV_REPO", "WAVEDEV_EVENT", "WAVEDEV_GUIDE",
               "WAVEDEV_EVENT_CHAT", "WAVEDEV_LAUNCH"}
RESERVED_META = {"status", "dropped_reason", "merged_into", "split_from", "depends_on"}


def _load(path) -> dict:
    try:
        with path.open("rb") as stream:
            return load_config(path, tomllib.load(stream))
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
        raise WavedevError(f"{path}: {exc}") from exc


def _merge(base: dict, layer: dict, *, top: bool = True) -> dict:
    result = base.copy()
    for key, value in layer.items():
        previous = base.get(key)
        if isinstance(previous, dict) and isinstance(value, dict):
            value = _merge(previous, value, top=False)
        elif top and key == "on" and isinstance(previous, list) and isinstance(value, list):
            value = previous + value
        result[key] = value
    return result


def deep_merge(base: dict, layer: dict) -> dict:
    if not isinstance(base, dict) or not isinstance(layer, dict):
        raise WavedevError("config must be a table")
    return _merge(base, layer, top=False)


def parse_value(raw: str):
    try:
        return tomllib.loads("v = " + raw)["v"]
    except tomllib.TOMLDecodeError:
        return raw


def _from_env(env: Mapping[str, str]) -> dict:
    layer = {}
    for name, raw in env.items():
        if not name.startswith("WAVEDEV_") or name in _NOT_CONFIG:
            continue
        value = parse_value(raw)
        for key in reversed(name.removeprefix("WAVEDEV_").lower().split("__")):
            value = {key: value}
        layer = _merge(layer, value)
    return layer


@cache
def _defaults() -> dict:
    return _load(files("wavedev") / "data" / "defaults.toml")


def resolve(wave: Path, guide_meta: dict | None = None, overrides: dict | None = None,
            flags: dict | None = None, env: Mapping[str, str] | None = None,
            home: Path | None = None) -> dict:
    home = (home if home is not None else Path.home()).resolve()
    wave = wave.resolve()
    directories = []
    for directory in (wave, *wave.parents):
        if directory == home:
            break
        layer = _load(directory / "wavedev.toml")
        stop = layer.pop("root", False) is True
        directories.append(layer)
        if stop:
            break

    layers = [
        _defaults(),
        _load(home / ".config/wavedev/config.toml"),
        *reversed(directories),
        _load(wavedev_dir(wave) / "config.toml"),
        {k: v for k, v in (guide_meta or {}).items() if k not in RESERVED_META},
        overrides or {}, _from_env(os.environ if env is None else env), flags or {},
    ]
    definitions = {"profiles": {}, "chats": {}}
    for layer in layers:
        for key in definitions:
            if key in layer:
                table = layer[key]
                if not isinstance(table, dict) or not all(isinstance(v, dict) for v in table.values()):
                    raise WavedevError(f"{key} must contain named tables")
                for name, body in table.items():
                    definitions[key][name] = _merge(definitions[key].get(name, {}), body)

    config = {}
    expanded = set()
    for layer in layers:
        if "profile" in layer:
            name = layer["profile"]
            if not isinstance(name, str) or name not in definitions["profiles"]:
                raise WavedevError(f"Unknown profile: {name!r}")
            profile = definitions["profiles"][name]
            if name in expanded:
                profile = {k: v for k, v in profile.items() if k != "on"}
            expanded.add(name)
            layer = _merge(profile, layer)
        config = _merge(config, {k: v for k, v in layer.items() if k not in definitions})
    return config | definitions


def _role_override(cfg: dict, role: str) -> dict:
    override = (cfg.get("role_overrides") or {}).get(role, {})
    if not isinstance(override, dict):
        raise WavedevError(f"role_overrides.{role} must be a table")
    return override


def resolve_role_chat(cfg: dict, role: str) -> tuple[str, dict]:
    profile = cfg["roles"].get(role)
    if profile not in cfg["chats"]:
        raise WavedevError(f"unknown chat profile: {profile}")
    settings = dict(cfg["chats"][profile])
    override = _role_override(cfg, role)
    if override.get("harness"):
        settings["harness"] = override["harness"]
    model = override.get("model")
    if model:
        if model.startswith(":"):
            effort = model[1:]
            if not effort:
                raise WavedevError("effort override cannot be empty")
            base = str(settings.get("model", "")).partition(":")[0]
            if not base:
                raise WavedevError(f"cannot apply effort {model!r}: role {role} has no base model")
            model = f"{base}:{effort}"
        settings["model"] = model
    return profile, settings


def role_prompt(cfg: dict, role: str, chat_settings: dict) -> dict:
    override = _role_override(cfg, role)
    role_includes = override.get("include", [])
    chat_includes = chat_settings.get("include", [])
    for includes in (role_includes, chat_includes):
        if not isinstance(includes, list) or not all(isinstance(item, str) for item in includes):
            raise WavedevError(f"include for role {role} must be a list of text or @path entries")
    # Keep the ask template so the fork always receives the question.
    prompt = "" if role == "ask" else chat_settings.get("prompt") or override.get("prompt", "")
    if not isinstance(prompt, str):
        raise WavedevError(f"prompt for role {role} must be text or an @path")
    return {"include": role_includes + chat_includes, "prompt": prompt}


_PROFILE_FLAGS = {"plan": True, "isolation": "none", "code_changes": True, "auto_manager": True}


def _describe_roles(cfg, overrides=None):
    roles = {}
    for role in ("planner", "manager", "plan", "impl", "review", "ask"):
        try:
            profile, settings = resolve_role_chat(cfg, role)
            prompt = role_prompt(cfg, role, settings)
            changed = bool((cfg.get("role_overrides") or {}).get(role)
                           or overrides and (overrides.get("roles") or {}).get(role))
        except WavedevError:
            profile, settings, changed = cfg["roles"].get(role), {}, False
            prompt = {"include": [], "prompt": ""}
        roles[role] = {"chat": profile, "harness": settings.get("harness"), "model": settings.get("model"), **prompt}
        if overrides is not None:
            roles[role]["overridden"] = changed
    return roles


def describe(wave: Path, gid: str | None = None) -> dict:
    from . import guides, store

    record = store.read_json(store.wavedev_dir(wave) / "wave.json") or {}
    if gid is not None:
        guide = guides.lookup(wave, gid)
        gid = guide.id
        overrides = guides.load_state(wave, gid)["overrides"]
        cfg = resolve(wave, guide.meta, overrides)
    else:
        overrides = {}
        cfg = resolve(wave)

    profiles = {}
    for name in sorted(cfg["profiles"]):
        pcfg = resolve(wave, flags={"profile": name})
        profiles[name] = {key: pcfg[key] for key in _PROFILE_FLAGS}
        profiles[name]["roles"] = _describe_roles(pcfg)
    return {
        "wave": record.get("id", wave.name), "wave_path": str(wave.resolve()), "guide": gid,
        "profile": cfg["profile"], "frontend": cfg["frontend"], "session": cfg["session"],
        **{key: cfg[key] for key in _PROFILE_FLAGS},
        "commit": {"instruct": cfg["commit"]["instruct"]}, "overrides": overrides,
        "roles": _describe_roles(cfg, overrides), "profiles": profiles,
        "chats": {name: {"harness": body.get("harness"), "model": body.get("model")}
                  for name, body in sorted(cfg["chats"].items())},
    }


def format_summary(info: dict) -> str:
    def chat(body):
        return f"harness={body['harness'] or '-'} model={body['model'] or '-'}"

    def prompt_ref(value):
        return value if value.startswith("@") else f"text({len(value)} chars)"

    guide = f"  guide {info['guide']}" if info["guide"] else ""
    lines = [
        f"Wave {info['wave']}{guide}  {info['wave_path']}",
        f"profile={info['profile']} frontend={info['frontend']} session={info['session']}",
        " ".join(f"{key}={info[key]}" for key in _PROFILE_FLAGS) + f" commit.instruct={info['commit']['instruct']}",
        "Roles:",
    ]
    for role, body in info["roles"].items():
        marker = " (overridden)" if body["overridden"] else ""
        includes = ",".join(map(prompt_ref, body["include"]))
        options = f" include={includes}" if includes else ""
        if body["prompt"]:
            options += f" prompt={prompt_ref(body['prompt'])}"
        lines.append(f"  {role}: {body['chat']} ({chat(body)}){options}{marker}")
    if info["overrides"]:
        lines.append("Guide overrides:")
        lines.extend(f"  {key}={value}" for key, value in info["overrides"].items())
    lines.append("Profiles:")
    for name, profile in info["profiles"].items():
        flags = [f"{k}={profile[k]}" for k, default in _PROFILE_FLAGS.items() if profile[k] != default]
        roles = [f"{r}={s['chat']}({chat(s)})" for r, s in profile["roles"].items()]
        lines.append(f"  {name}: " + " ".join(flags + roles))
    lines.append("Chats:")
    lines.extend(f"  {name}: {chat(body)}" for name, body in info["chats"].items())
    return "\n".join(lines)
