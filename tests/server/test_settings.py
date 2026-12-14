"""Tests for Core's settings, config.toml loading, and validation errors."""

import re
from pathlib import Path

import pytest
from groundly_server import __main__ as server_main
from groundly_server.infra.supervisor import rag_supervisor
from groundly_server.settings import ConfigError, Settings


def load(home: Path, text: str) -> Settings:
    (home / "config.toml").write_text(text)
    return Settings.load(home)


def test_every_key_is_optional_and_other_sections_are_ignored(tmp_path: Path) -> None:
    defaults = Settings.load(tmp_path)  # no file
    assert defaults.rag_idle_seconds == 900
    assert defaults.embedder_idle_seconds == 600
    assert defaults.reranker_idle_seconds == 300

    s = load(
        tmp_path,
        '[web]\nport = "x"\n[services.rag]\nidle_seconds = 0\n[models.idle]\nreranker_seconds = 5\n',
    )
    assert (s.rag_idle_seconds, s.embedder_idle_seconds, s.reranker_idle_seconds) == (0, 600, 5)


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("[services.rag]\nidle_seconds = -1\n", "services.rag.idle_seconds"),
        ("[services.rag]\nidle_seconds = true\n", "services.rag.idle_seconds"),
        ("[services.rag]\nidle_seconds = 1.5\n", "services.rag.idle_seconds"),
        ("[models.idle]\nembeder_seconds = 1\n", "models.idle.embeder_seconds"),
        ("[services]\nrag = 3\n", "services.rag"),
        ("[services.rag\n", "line 1"),
        ("services = 1\n", "services"),
        ("models = 1\n", "models"),
        ("[models]\nidle = 2\n", "models.idle"),
        ("[services.rag]\nextra = 1\n", "services.rag.extra"),
        ("[models.idle]\nreranker_seconds = false\n", "models.idle.reranker_seconds"),
    ],
)
def test_a_bad_value_names_its_key(tmp_path: Path, text: str, named: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(named)) as info:
        load(tmp_path, text)
    assert "config.toml" in str(info.value) and "\n" not in str(info.value)


def test_from_env_reads_config_and_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setenv("GROUNDLY_PORT", "9123")
    (tmp_path / "config.toml").write_text("[models.idle]\nembedder_seconds = 42\n")
    s = Settings.from_env()
    assert s.home == tmp_path
    assert s.port == 9123
    assert s.embedder_idle_seconds == 42


def test_rag_supervisor_passes_config_timers(tmp_path: Path) -> None:
    s = Settings(
        home=tmp_path,
        rag_idle_seconds=120,
        embedder_idle_seconds=45,
        reranker_idle_seconds=15,
    )
    sup = rag_supervisor(s)
    assert sup._idle_seconds == 120
    assert sup._env["GROUNDLY_RAG_EMBEDDER_IDLE"] == "45"
    assert sup._env["GROUNDLY_RAG_RERANKER_IDLE"] == "15"
    assert sup._env["HF_HUB_OFFLINE"] == "1"
    assert sup._env["HF_HUB_DISABLE_TELEMETRY"] == "1"


def test_main_exits_with_config_error_before_binding_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[services.rag]\nidle_seconds = -5\n")
    bound = False

    def fail_if_bound(_port: int):
        nonlocal bound
        bound = True
        raise AssertionError("must not bind port on bad config")

    monkeypatch.setattr(server_main, "_bind", fail_if_bound)
    with pytest.raises(SystemExit) as info:
        server_main.main()
    assert not bound
    assert "services.rag.idle_seconds" in str(info.value)
    assert "config.toml" in str(info.value)
    assert "\n" not in str(info.value)


def test_non_utf8_config_raises_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_bytes(b"\xff\xfe[services.rag]\n")
    with pytest.raises(ConfigError) as info:
        Settings.load(tmp_path)
    assert "config.toml" in str(info.value)
    assert "\n" not in str(info.value)
