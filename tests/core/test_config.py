"""groundly/core/config.py: settings + the config-set writer."""

from pathlib import Path

import pytest

from groundly.core.config import (
    BackupSettings,
    ConfigKeyError,
    Settings,
    config_path,
    load_settings,
    render_config_toml,
    set_key,
)
from groundly.core.paths import remote_db_path


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def test_settings_default_when_no_file():
    s = load_settings()
    assert s.ingestion.timeout_seconds == 300
    assert s.ingestion.max_image_pixels == 100_000_000
    assert s.ingestion.max_pages == 2000
    assert s.ingestion.max_file_size_mb is None  # unlimited by default
    assert s.retrieval.top_k == 8
    assert s.retrieval.rerank is True


def test_render_then_load_round_trips(home):
    (home / "config.toml").write_text(render_config_toml(Settings()))
    s = load_settings()
    assert s.ingestion.timeout_seconds == 300
    assert s.retrieval.rerank is True


def test_set_settings_int(home):
    set_key("ingestion.timeout_seconds", "600")
    assert load_settings().ingestion.timeout_seconds == 600


def test_set_settings_bool(home):
    set_key("retrieval.rerank", "false")
    assert load_settings().retrieval.rerank is False


def test_set_max_file_size(home):
    assert load_settings().ingestion.max_file_size_mb is None
    set_key("ingestion.max_file_size_mb", "50")
    assert load_settings().ingestion.max_file_size_mb == 50


def test_set_preserves_other_sections(home):
    set_key("retrieval.top_k", "12")
    set_key("ingestion.timeout_seconds", "700")
    # the whole file is regenerated, so a section the writer forgets is lost on the next set
    assert load_settings().retrieval.top_k == 12
    assert load_settings().ingestion.timeout_seconds == 700


def test_unknown_section_lists_valid(home):
    with pytest.raises(ConfigKeyError) as exc:
        set_key("nope.field", "x")
    assert "ingestion" in str(exc.value) and "retrieval" in str(exc.value)


def test_retired_provider_section_is_unknown(home):
    with pytest.raises(ConfigKeyError, match="unknown config section 'extraction'"):
        set_key("extraction.model", "m")


def test_unknown_field_rejected(home):
    with pytest.raises(ConfigKeyError):
        set_key("ingestion.nope", "1")


def test_bad_type_rejected(home):
    with pytest.raises(ConfigKeyError):
        set_key("ingestion.timeout_seconds", "abc")


def test_non_dotted_key_rejected(home):
    with pytest.raises(ConfigKeyError):
        set_key("chat", "x")


def test_config_path_under_home(home):
    assert config_path() == home / "config.toml"


def test_config_with_retired_sections_still_loads(home):
    """A config.toml written before the cut carries provider, [llm] and [graph] sections.
    Loading must ignore them, never reject them — the student's own file is the deployed
    state, and there is no server to migrate."""
    (home / "config.toml").write_text(
        '[providers.extraction]\nbase_url = "http://e"\nmodel = "e"\napi_key = "sk-secret"\n'
        "[llm]\ntimeout_seconds = 60\n"
        "[graph]\ncontext_window = 8192\n"
        "[retrieval]\ntop_k = 5\n"
    )
    assert load_settings().retrieval.top_k == 5

    set_key("ingestion.timeout_seconds", "700")  # whole-file rewrite sheds them, key included
    text = (home / "config.toml").read_text()
    assert "providers" not in text and "[graph]" not in text and "sk-secret" not in text
    assert load_settings().retrieval.top_k == 5


def test_set_top_k(home):
    set_key("retrieval.top_k", "12")
    assert load_settings().retrieval.top_k == 12


def test_legacy_context_k_is_ignored(home):
    config_path().write_text("[retrieval]\ncontext_k = 3\n")
    assert load_settings().retrieval.top_k == 8


@pytest.mark.parametrize("value", ["none", "None", "NULL"])
def test_none_unsets_nullable_field(home, value):
    set_key("ingestion.max_file_size_mb", "50")
    set_key("ingestion.max_file_size_mb", value)
    assert load_settings().ingestion.max_file_size_mb is None


@pytest.mark.parametrize(
    ("key", "value", "phrase"),
    [
        ("retrieval.top_k", "lots", "expected an integer"),
        ("retrieval.rerank", "maybe", "expected true or false"),
        ("ingestion.timeout_seconds", "soon", "expected a number"),
        ("ingestion.max_file_size_mb", "big", "expected a number or 'none'"),
    ],
)
def test_bad_value_error_is_plain_language(home, key, value, phrase):
    with pytest.raises(ConfigKeyError) as exc:
        set_key(key, value)
    assert phrase in str(exc.value)
    assert "|" not in str(exc.value) and "<class" not in str(exc.value)


def test_web_tailscale_default_and_round_trip(home):
    assert load_settings().web.tailscale is False
    assert remote_db_path() == home / "remote.db"
    set_key("web.tailscale", "true")
    assert load_settings().web.tailscale is True
    assert "[web]" in config_path().read_text()
    set_key("retrieval.top_k", "12")
    assert load_settings().web.tailscale is True


def test_unknown_section_lists_web(home):
    with pytest.raises(ConfigKeyError) as exc:
        set_key("nope.field", "x")
    assert "web" in str(exc.value)


def test_backup_settings_default_off(home):
    assert load_settings().backup == BackupSettings(dir=None, auto=False)


def test_backup_dir_expands_tilde_and_refuses_relative(home):
    set_key("backup.dir", "~/My Drive/Groundly")
    assert load_settings().backup.dir == str(Path.home() / "My Drive" / "Groundly")
    with pytest.raises(ConfigKeyError, match="backup folder must be an absolute path"):
        set_key("backup.dir", "rel/dir")


def test_backup_dir_with_quotes_and_backslash_round_trips(home):
    set_key("backup.dir", '/tmp/a "b" \\c')
    assert load_settings().backup.dir == '/tmp/a "b" \\c'


def test_backup_auto_set_and_rendered(home):
    set_key("backup.auto", "true")
    assert "auto = true" in config_path().read_text()


def test_backup_dir_none_clears(home):
    set_key("backup.dir", "/tmp/x")
    set_key("backup.dir", "none")
    assert load_settings().backup.dir is None


def test_a_backup_dir_with_control_characters_round_trips(home):
    folder = '/Volumes/d\x7fr\x01"\\ive/Groundly'
    set_key("backup.dir", folder)
    assert load_settings().backup.dir == folder
    assert [p.name for p in home.iterdir()] == ["config.toml"]  # no tmp file left


def test_old_config_file_loads_unchanged_without_rewriting_disk(home):
    legacy = (
        '[providers.extraction]\nbase_url = "http://legacy"\nmodel = "e"\napi_key = "sk-old"\n'
        '[providers.generation]\nbase_url = "http://legacy-gen"\nmodel = "g"\n'
        "[llm]\ntimeout_seconds = 60\n"
        "[graph]\ncontext_window = 8192\n"
        "[ingestion]\ntimeout_seconds = 450\nmax_pages = 1500\n"
        "[retrieval]\ntop_k = 6\ncontext_k = 4\nrerank = false\n"
    )
    cfg = home / "config.toml"
    cfg.write_text(legacy, encoding="utf-8")

    s = load_settings()
    assert s.ingestion.timeout_seconds == 450
    assert s.ingestion.max_pages == 1500
    assert s.ingestion.max_image_pixels == 100_000_000
    assert s.ingestion.max_file_size_mb is None
    assert s.retrieval.top_k == 6
    assert s.retrieval.rerank is False
    assert s.web.tailscale is False
    assert s.backup == BackupSettings(dir=None, auto=False)
    assert cfg.read_text(encoding="utf-8") == legacy


def test_ordinary_search_honors_explicit_rerank_false_over_workspace_default(home):
    from groundly.retrieval.vector import search
    from tests.conftest import StubEmbedder, seed_course

    seed_course("PDSS")
    # Default workspace setting enables rerank=True (and explicit config.toml confirms it).
    assert load_settings().retrieval.rerank is True
    set_key("retrieval.rerank", "true")

    class FailingReranker:
        def compute_score(self, pairs):
            raise AssertionError("reranker must not run when rerank=False")

    hits = search(
        "PDSS",
        "deadlock",
        embedder=StubEmbedder(),
        reranker=FailingReranker(),
        rerank=False,
    )
    assert hits

    # When workspace disables rerank, explicit rerank=True still runs reranker and rerank=None skips it.
    set_key("retrieval.rerank", "false")
    reranked_calls: list[int] = []

    class CountingReranker:
        def compute_score(self, pairs):
            reranked_calls.append(len(pairs))
            return [1.0 for _ in pairs]

    search(
        "PDSS",
        "deadlock",
        embedder=StubEmbedder(),
        reranker=CountingReranker(),
        rerank=None,
    )
    assert reranked_calls == []

    search(
        "PDSS",
        "deadlock",
        embedder=StubEmbedder(),
        reranker=CountingReranker(),
        rerank=True,
    )
    assert len(reranked_calls) == 1
