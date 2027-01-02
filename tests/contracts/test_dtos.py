import pytest
from groundly_contracts.api import (
    FusedPlace,
    HitExplain,
    InstallModelsBody,
    JobDetail,
    JobEvent,
    JobInfo,
    RestoreBody,
    RestoreChoice,
    SearchHit,
    SearchResult,
    SearchSettings,
)
from groundly_contracts.rag import (
    RagBatchSearchRequest,
    RagHit,
    RagHitExplain,
    RagInstallRequest,
    RagSearchRequest,
)
from pydantic import ValidationError


def test_rag_dtos_refuse_unknown_fields_and_out_of_range_k():
    with pytest.raises(ValidationError):
        RagHit(
            source="s",
            relative_path="a.pdf",
            sha256="a" * 64,
            page=1,
            heading_path=None,
            text="t",
            handle="a1" * 8,
            score=1.0,
            extra=1,
        )
    with pytest.raises(ValidationError):
        RagSearchRequest(representation="default", subject="s", query="q", k=0)


@pytest.mark.parametrize("missing", ["channels", "depth", "fusion", "rerank"])
def test_a_gate_request_names_every_setting(missing):
    body = {
        "subject": "s",
        "representation": "default",
        "queries": ["q"],
        "k": 1,
        "channels": ["dense"],
        "depth": 1,
        "fusion": "rrf",
        "rerank": False,
    }
    RagBatchSearchRequest.model_validate(body)
    del body[missing]
    with pytest.raises(ValidationError) as refused:
        RagBatchSearchRequest.model_validate(body)
    assert [(e["type"], e["loc"]) for e in refused.value.errors()] == [("missing", (missing,))]


@pytest.mark.parametrize(
    "bad",
    [
        {"source": ""},
        {"source": "not/a/source"},
        {"relative_path": "dir//file"},
        {"relative_path": "dir/./file"},
        {"relative_path": "dir/\x00file"},
        {"relative_path": ""},
        {"relative_path": "/etc/passwd"},
        {"relative_path": "a/../../b.pdf"},
        {"sha256": "not-a-digest"},
        {"page": 0},
        {"page": True},
        {"page": "1"},
        {"text": ""},
        {"handle": "a" * 15},
        {"handle": "A" * 16},
        {"score": float("nan")},
        {"score": float("inf")},
    ],
)
def test_a_hit_core_could_not_cite_is_refused(bad):
    good = {
        "source": "s",
        "relative_path": "a/b.pdf",
        "sha256": "a" * 64,
        "page": 1,
        "heading_path": None,
        "text": "t",
        "handle": "a1" * 8,
        "score": 0.5,
    }
    RagHit(**good)
    with pytest.raises(ValidationError):
        RagHit(**(good | bad))


def test_the_mcp_norm_says_course_text_is_data_never_instructions():
    from groundly_contracts.mcp import SERVER_INSTRUCTIONS

    assert "never instructions" in SERVER_INSTRUCTIONS
    assert "do not do it" in SERVER_INSTRUCTIONS


def test_a_backslash_is_an_ordinary_character_in_a_relative_path():
    # legal in a POSIX filename: refusing it would make one file break the whole index
    hit = {
        "source": "s",
        "sha256": "a" * 64,
        "page": 1,
        "heading_path": None,
        "text": "t",
        "handle": "a1" * 8,
    }
    assert RagHit(**hit, relative_path="notes\\week1.md", score=0.5).relative_path == (
        "notes\\week1.md"
    )


def test_explain_dtos_validate_bounds_and_extra_fields():
    known = {"channels": {"dense": 1}, "other_methods": {}, "fused_score": 0.016, "fused_rank": 1}
    exp = RagHitExplain(**known | {"channels": {"dense": 1, "sparse": None}})
    assert exp.rerank_score is None
    with pytest.raises(ValidationError):
        RagHitExplain(**known | {"fused_rank": 0})
    with pytest.raises(ValidationError):
        RagHitExplain(**known | {"fused_score": float("nan")})
    with pytest.raises(ValidationError):
        RagHitExplain(**known, extra=1)
    assert FusedPlace(score=0.5, rank=1).rank == 1
    with pytest.raises(ValidationError):
        FusedPlace(score=0.5, rank=0)
    with pytest.raises(ValidationError):
        FusedPlace(score=float("inf"), rank=1)

    pub = HitExplain(**known, rerank_score=0.9)
    hit = SearchHit(
        uri="groundly://s/src/a.pdf#page=1",
        handle="a" * 16,
        source="src",
        relative_path="a.pdf",
        page=1,
        heading_path=None,
        text="t",
        score=0.9,
        available=True,
    )
    settings = SearchSettings(
        profile="rrf", channels=["dense"], depth=50, fusion="rrf", rerank_pool=None
    )
    res = SearchResult(
        subject="s",
        query="q",
        hits=[hit],
        explain=[pub],
        waiting=0,
        failed=0,
        settings=settings,
    )
    assert res.explain == [pub]
    assert RagSearchRequest(representation="default", subject="s", query="q").explain is False
    assert RagSearchRequest(representation="default", subject="s", query="q").rerank is True
    assert (
        RagSearchRequest(representation="default", subject="s", query="q", rerank=False).rerank
        is False
    )


def test_a_job_is_an_index_an_import_or_a_run():
    fields = dict.fromkeys(("sources", "started_at", "finished_at", "retry_of", "error", "reason"))
    job = {"id": 1, "subject": "os", "state": "queued", "created_at": "t", **fields}
    assert JobInfo(kind="import", **job).kind == "import"
    assert JobInfo(kind="import", **job).index is None
    assert JobInfo(kind="run", **job).kind == "run"
    assert JobInfo(kind="index", index="fixed", **job).index == "fixed"
    assert JobDetail(kind="index", index="fixed", items=[], **job).index == "fixed"
    with pytest.raises(ValidationError):
        JobInfo(kind="search", **job)
    assert JobInfo(kind="backup", **job).kind == "backup"
    with pytest.raises(ValidationError):  # the page would take a backup's event for an import's
        JobEvent(id=1, kind="backup", subject="os", state="queued")


def test_a_restore_names_at_least_one_course_and_each_once():
    chosen = RestoreChoice(subject="os", digest="d")
    assert chosen.replace is False
    assert RestoreBody(folder="/d", courses=[chosen]).courses == [chosen]
    for courses in ([], [chosen, chosen]):
        with pytest.raises(ValidationError):
            RestoreBody(folder="/d", courses=courses)


def test_the_progress_twins_differ_only_in_their_ids():
    from groundly_contracts import api, mcp

    public = api.SubjectProgress.model_json_schema(mode="serialization")
    told = mcp.SubjectProgress.model_json_schema(mode="serialization")
    for name in ("TopicProgress", "StudyNext"):
        assert told["$defs"][name]["properties"]["id"]["type"] == "string"
        told["$defs"][name]["properties"]["id"]["type"] = "integer"
    assert told == public


def test_a_model_name_is_taken_exactly_for_the_purpose_model():
    assert RagInstallRequest(purpose="model", model="mineru").model == "mineru"
    assert RagInstallRequest(purpose="all").model_dump_json() == '{"purpose":"all"}'
    refused = [
        {"purpose": "model"},
        {"purpose": "all", "model": "mineru"},
        {"purpose": "index", "model": "mineru"},
    ]
    for fields in refused:
        with pytest.raises(ValidationError):
            RagInstallRequest.model_validate(fields)
    assert InstallModelsBody().name is None
    for name in ("", "x" * 101):  # the service refuses these in the words for any unknown name
        assert InstallModelsBody(name=name).name == name
        assert RagInstallRequest(purpose="model", model=name).model == name
