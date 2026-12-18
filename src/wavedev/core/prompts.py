from importlib.resources import files
from pathlib import Path
from string import Template

from . import config, store

APPROVED = "Plan approved. Implement it."


def content(wave: Path, value: str) -> str:
    return (wave / value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value


def _templates(wave, name):
    yield store.wavedev_dir(wave) / "prompts" / name
    home = Path.home().resolve()
    for directory in (wave, *wave.parents):
        if directory == home:
            break
        yield directory / "wavedev-prompts" / name
        if config._load(directory / "wavedev.toml").get("root") is True:
            break
    yield home / ".config/wavedev/prompts" / name
    yield files("wavedev") / "data" / "prompts" / name


def render(wave, name, cfg, chat_settings, variables) -> str:
    replacement = chat_settings.get("prompt")
    if replacement:
        template = content(wave, replacement)
    else:
        path = next(p for p in _templates(wave.resolve(), name + ".md") if p.is_file())
        template = path.read_text(encoding="utf-8")
    parts = [template, *(content(wave, item) for item in chat_settings.get("include", []))]
    if name in ("plan", "impl") and cfg["commit"]["instruct"] and cfg["commit"]["rules"]:
        parts.append(content(wave, cfg["commit"]["rules"]))
    return Template("\n\n".join(parts)).safe_substitute(variables)


def has_handoff_candidates(cfg, plan_settings, impl_settings) -> bool:
    """Compare references without reading files before approval is recorded."""
    includes = config.role_prompt(cfg, "impl", impl_settings)["include"]
    return bool(includes) and bool(set(includes).difference(config.role_prompt(cfg, "plan", plan_settings)["include"]))


def handoff_includes(wave, cfg, plan_settings, impl_settings) -> list[str]:
    """Return only include texts newly introduced by the impl role or chat."""
    includes = config.role_prompt(cfg, "impl", impl_settings)["include"]
    if not includes:
        return []
    seen = {content(wave, item) for item in config.role_prompt(cfg, "plan", plan_settings)["include"]}
    extra = []
    for item in dict.fromkeys(includes):
        text = content(wave, item)
        if text.strip() and text not in seen:
            seen.add(text)
            extra.append(text)
    return extra


def approval(extra: list[str], variables: dict) -> str:
    return Template("\n\n".join([APPROVED, *extra])).safe_substitute(variables)
