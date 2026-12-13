import os
import tomllib
from collections.abc import Mapping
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
        _load(files("wavedev") / "data" / "defaults.toml"),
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
