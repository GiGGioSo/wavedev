import pytest

from wavedev.core import WavedevError, guides
from wavedev.core.config import describe, format_summary, resolve, resolve_role_chat


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_each_layer_overrides_the_previous(tmp_path):
    wave = tmp_path / "project/wave"
    opts = {"env": {}, "home": tmp_path}
    assert resolve(wave, **opts)["session"] != "user"
    for path, value in [(tmp_path / ".config/wavedev/config.toml", "user"),
                        (wave.parent / "wavedev.toml", "project"),
                        (wave / ".wavedev/config.toml", "wave")]:
        put(path, f'session = "{value}"')
        assert resolve(wave, **opts)["session"] == value
    for layer, value in [("guide_meta", "guide"), ("overrides", "override"),
                         ("env", "environment"), ("flags", "flag")]:
        opts[layer] = {"WAVEDEV_SESSION" if layer == "env" else "session": value}
        assert resolve(wave, **opts)["session"] == value


def test_walk_includes_root_and_excludes_home(tmp_path):
    home = tmp_path / "home"
    root = home / "outer/project"
    wave = root / "wave"
    put(home / "wavedev.toml", 'invalid TOML!')
    put(root.parent / "wavedev.toml", 'above = true')
    put(root / "wavedev.toml", 'root = true\nproject = true\nlevel = 1')
    put(wave / "wavedev.toml", 'level = 2')
    cfg = resolve(wave, env={}, home=home)
    assert cfg["project"] and cfg["level"] == 2
    assert "root" not in cfg and "above" not in cfg
    (root / "wavedev.toml").unlink()
    assert resolve(wave, env={}, home=home)["above"] is True


def test_env_nested_keys_and_value_types(tmp_path):
    env = {"WAVEDEV_COMMIT__INSTRUCT": "false", "WAVEDEV_NUMBER": "42",
           "WAVEDEV_ADD_DIRS": '["src", "tests"]', "WAVEDEV_PROFILES__DEFAULT__ROLES__IMPL": "cheap",
           "WAVEDEV_WAVE": "runtime", "WAVEDEV_CHAT": "runtime", "WAVEDEV_REPO": "/elsewhere"}
    cfg = resolve(tmp_path / "wave", env=env, home=tmp_path)
    assert cfg["commit"]["instruct"] is False and cfg["number"] == 42
    assert cfg["add_dirs"] == ["src", "tests"] and cfg["roles"]["impl"] == "cheap"
    assert "wave" not in cfg and "chat" not in cfg and cfg["repo"] == ""


def test_profile_definitions_merge_before_expansion(tmp_path):
    wave = tmp_path / "wave"
    put(tmp_path / ".config/wavedev/config.toml", '''
profile = "focused"
[roles]
impl = "local"
[profiles.focused.roles]
planner = "fast"
[chats.fast]
harness = "claude"
''')
    put(wave / ".wavedev/config.toml", '''
[profiles.focused.roles]
impl = "fast"
review = "fast"
[chats.fast]
model = "small"
''')
    cfg = resolve(wave, env={}, home=tmp_path)
    assert cfg["profiles"]["focused"]["roles"] == dict(planner="fast", impl="fast", review="fast")
    assert cfg["roles"]["planner"] == cfg["roles"]["review"] == "fast"
    assert cfg["roles"]["impl"] == "local"
    assert cfg["chats"]["fast"] == dict(harness="claude", model="small")


def test_profile_handlers_append_across_layers_only_once(tmp_path):
    wave = tmp_path / "wave"
    for path, event in [(tmp_path / ".config/wavedev/config.toml", "first"),
                        (wave / ".wavedev/config.toml", "second")]:
        put(path, f'profile = "focused"\n[[profiles.focused.on]]\nevent = "{event}"')
    assert resolve(wave, env={}, home=tmp_path)["on"] == [{"event": "first"}, {"event": "second"}]


def test_guide_switches_profile_but_not_lifecycle_metadata(tmp_path):
    wave = tmp_path / "wave"
    put(wave / "wavedev.toml", '[profiles.small.roles]\nimpl = "cheap"')
    metadata = dict(status="dropped", dropped_reason="other", merged_into="02", split_from="03", depends_on=["04"])
    cfg = resolve(wave, guide_meta=metadata | {"profile": "small"}, env={}, home=tmp_path)
    assert cfg["roles"]["impl"] == "cheap" and cfg["profile"] == "small"
    assert metadata.keys().isdisjoint(cfg)


def test_handlers_append_only_at_top_level(tmp_path):
    wave = tmp_path / "wave"
    put(wave / "wavedev.toml", 'add_dirs = ["first"]\n[notify]\non = [1]\n[[on]]\nevent = "first"')
    cfg = resolve(wave, flags={"add_dirs": ["last"], "on": [{"event": "last"}], "notify": {"on": [2]}},
                  env={}, home=tmp_path)
    assert cfg["on"] == [{"event": "first"}, {"event": "last"}]
    assert cfg["add_dirs"] == ["last"] and cfg["notify"]["on"] == [2]


def test_unknown_profile_is_an_error(tmp_path):
    with pytest.raises(WavedevError, match="nonexistent"):
        resolve(tmp_path / "wave", flags={"profile": "nonexistent"}, env={}, home=tmp_path)


def test_invalid_config_names_file(tmp_path):
    path = tmp_path / "wave/.wavedev/config.toml"
    put(path, '[unterminated')
    with pytest.raises(WavedevError) as error:
        resolve(tmp_path / "wave", env={}, home=tmp_path)
    assert str(path) in str(error.value)


def test_role_chat_overrides_leave_shared_chat_intact():
    override = {"model": "other:high", "harness": "local"}
    cfg = {"roles": {"impl": "shared", "plan": "shared"}, "role_overrides": {"impl": override},
           "chats": {"shared": {"model": "base:low", "harness": "remote", "args": ["extra"]}}}
    assert resolve_role_chat(cfg, "impl") == ("shared", {"model": "other:high", "harness": "local", "args": ["extra"]})
    override["model"] = ":medium"
    assert resolve_role_chat(cfg, "impl")[1]["model"] == "base:medium"
    assert resolve_role_chat(cfg, "plan")[1] == {"model": "base:low", "harness": "remote", "args": ["extra"]}


@pytest.mark.parametrize(("override", "error"), [
    ({"model": ":"}, "cannot be empty"), ({"model": ":high"}, "no base model"), ("broken", "must be a table"),
])
def test_invalid_role_override(override, error):
    cfg = {"roles": {"impl": "local"}, "chats": {"local": {}}, "role_overrides": {"impl": override}}
    with pytest.raises(WavedevError, match=error):
        resolve_role_chat(cfg, "impl")


def test_describe_includes_effective_profiles_and_separates_guide_overrides(wave):
    put(wave / "wavedev.toml", """
[roles]
review = "special"
[chats.special]
model = "small"
harness = "local"
[profiles.quick]
plan = false
roles.impl = "cheap"
[profiles.quick.role_overrides.review]
include = ["@review.md"]
prompt = "@review-template.md"
""")
    put(wave / "01_task.md", "---\nprofile: quick\n---\n")
    guides.set_setting(wave, "1", "roles.review.model", ":low", None)
    info = describe(wave, "1")
    assert info["guide"] == "01" and info["profile"] == "quick"
    assert info["roles"]["review"] == dict(chat="special", harness="local", model="small:low", overridden=True,
                                          include=["@review.md"], prompt="@review-template.md")
    quick = info["profiles"]["quick"]
    assert quick["roles"]["review"] == dict(chat="special", harness="local", model="small",
                                            include=["@review.md"], prompt="@review-template.md")
    assert quick["roles"]["impl"]["chat"] == "cheap"
    assert quick["plan"] is False
    summary = format_summary(info)
    for text in ("Roles:", "Guide overrides:", "Profiles:", "Chats:", "small:low", "quick: plan=False",
                 "review=special(harness=local model=small)", "include=@review.md", "prompt=@review-template.md"):
        assert text in summary
    assert "Guide overrides:" not in format_summary(describe(wave))
