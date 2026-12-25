"""The v1 → v2 parity matrix names every v1 capability exactly once, with a phase."""

import re
from pathlib import Path

MATRIX = Path(__file__).parents[2] / "docs" / "v2" / "parity.md"
ARCHITECTURE = MATRIX.parents[1] / "superpowers" / "specs" / "2026-12-09-v2-architecture-design.md"

MCP = {
    "list_subjects", "search", "get_page", "outline", "submit_tree", "submit_questions",
    "remove_questions", "progress", "review_answers", "topic", "groundly://{subject}/{filename}",
}  # fmt: skip
CLI = {
    "groundly " + verb
    for verb in (
        "index", "list", "title", "remove", "drop", "search", "import", "export", "backup",
        "restore", "config", "config set", "models install", "models uninstall",
        "skill install", "skill uninstall", "mcp", "serve", "start",
    )
}  # fmt: skip
API = {
    "GET /api/activity", "GET /api/auth", "GET /api/backup", "POST /api/backup/run",
    "POST /api/backup/settings", "POST /api/pair", "GET /api/remote",
    "POST /api/remote/devices/{id}/revoke", "POST /api/remote/revoke-all", "GET /api/restore",
    "POST /api/restore", "POST /api/restore/inspect", "GET /api/runs",
    "POST /api/runs/queue/remove", "POST /api/runs/refresh", "POST /api/runs/stop",
    "GET /api/runs/stream", "GET /api/subjects", "GET /api/subjects/{subject}/attempts",
    "POST /api/subjects/{subject}/attempts", "GET /api/subjects/{subject}/attempts/{id}",
    "GET /api/subjects/{subject}/export", "GET /api/subjects/{subject}/export/info",
    "POST /api/subjects/{subject}/questions/{id}/check", "POST /api/subjects/{subject}/runs",
    "GET /api/subjects/{subject}/test", "GET /api/subjects/{subject}/tree",
}  # fmt: skip
PAGE = {
    "/", "/pair", "/connections", "/s/{subject}", "/s/{subject}/test",
    "/s/{subject}/attempts/{id}", "/s/{subject}/materials/{id}",
}  # fmt: skip
BACKGROUND = {
    "start.json forwarding", "activity logging", "idle model unload", "schema upgrades",
    "extraction isolation per file",
}  # fmt: skip
AREAS = {
    "verification gate", "topic gate", "evidence and citations",
    "transactions and cancellation", "import/export trust boundary", "privacy boundary",
    "worker isolation", "local exposure", "ACP isolation",
}  # fmt: skip
STATUSES = {"pending", "ported", "redesigned", "retired"}


def _table(heading: str) -> list[list[str]]:
    section = MATRIX.read_text().split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")][2:]
    return [[cell.strip().strip("`") for cell in row.strip("|").split("|")] for row in rows]


def test_every_v1_capability_has_exactly_one_row():
    names = [row[0] for row in _table("Capabilities")]
    assert len(names) == len(set(names)), "duplicate capability rows"
    missing = (MCP | CLI | API | PAGE | BACKGROUND) - set(names)
    assert not missing, sorted(missing)


def test_capability_rows_are_well_formed():
    for name, kind, ref, phase, status, decision, tests in _table("Capabilities"):
        assert kind in {"mcp", "cli", "api", "page", "background"}, name
        assert ref, f"{name}: no v1 reference"
        assert phase.isdigit() and 0 <= int(phase) <= 10, f"{name}: phase {phase!r}"
        assert status in STATUSES, f"{name}: status {status!r}"
        if status in {"redesigned", "retired"}:
            assert decision, f"{name}: {status} without a decision"
        if status in {"ported", "redesigned"}:
            assert tests, f"{name}: {status} without v2 tests"


def test_every_v2_test_a_capability_names_exists():
    root = MATRIX.parents[2]
    missing = []
    for name, *_, tests in _table("Capabilities"):
        for ref in filter(None, (part.strip(" `") for part in tests.split(","))):
            path, _, test = ref.partition("::")
            file = root / path
            if not file.is_file() or not re.search(
                rf"^(async )?def {re.escape(test)}\(", file.read_text(), re.MULTILINE
            ):
                missing.append(f"{name}: {ref}")
    assert not missing, missing


def test_every_high_risk_area_names_a_v1_test():
    rows = _table("High-risk behavior tests")
    assert {row[0] for row in rows} == AREAS
    for area, test, phase in rows:
        assert re.fullmatch(r"tests/[\w/]+\.py::test_\w+", test), f"{area}: {test!r}"
        assert phase.isdigit() and 0 <= int(phase) <= 10, f"{area}: phase {phase!r}"


def test_phase_seven_capabilities_name_v2_tests():
    for name, _, _, phase, status, _, tests in _table("Capabilities"):
        if phase == "7":
            assert status in {"ported", "redesigned"} and tests, name


def test_phase_eight_a_capabilities_name_v2_tests():
    eight_a = {
        "POST /api/subjects/{subject}/runs",
        "GET /api/runs",
        "POST /api/runs/queue/remove",
        "POST /api/runs/stop",
        "GET /api/runs/stream",
        "Run queue",
    }
    rows = {row[0]: row for row in _table("Capabilities")}
    for name in eight_a:
        _, _, _, phase, status, _, tests = rows[name]
        assert phase == "8" and status == "redesigned" and tests, name


def test_phase_eight_d_capabilities_name_v2_tests():
    eight_d = {
        "/": "tests/browser/test_sidebar.py::test_the_root_opens_the_last_course_or_the_first_that_opens",
        "/s/{subject}": "tests/browser/test_course_tabs.py::test_the_open_tab_is_in_the_address",
        "Header status pill": "tests/browser/test_status_group.py::test_the_group_shows_each_state",
        "Appearance: dark, light or the computer's setting": (
            "tests/browser/test_appearance.py::test_a_stored_choice_beats_the_computers_setting"
        ),
        "Run queue": "tests/browser/test_sidebar.py::test_stop_on_a_row_stops_its_run",
        "progress": "tests/integration/test_practice_tools.py::test_the_tool_and_the_page_name_the_same_topic",
        "GET /api/subjects": "tests/server/test_subject_commands.py::test_a_damaged_database_costs_only_its_own_course",
    }
    rows = {row[0]: row for row in _table("Capabilities")}
    for name, evidence in eight_d.items():
        _, _, _, _, status, decision, tests = rows[name]
        assert status == "redesigned" and "8d" in decision and evidence in tests, name
    for name in ("Header status pill", "Appearance: dark, light or the computer's setting"):
        assert rows[name][3] == "8", name


def _unbuilt_cards() -> set[str]:
    order = ARCHITECTURE.read_text().split("### Order of the remaining work\n", 1)[1]
    section = re.split(r"\n#{2,3} ", order, maxsplit=1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")][2:]
    return {key for row in rows for key in re.findall(r"\[`([a-z0-9-]+)`\]", row.split("|")[2])}


def test_every_pending_capability_names_an_unbuilt_card():
    cards = _unbuilt_cards()
    for name, _, _, _, status, decision, _ in _table("Capabilities"):
        if status == "pending":
            # `_table` already took the first backtick off.
            assert re.split(r"[`,; ]", decision, maxsplit=1)[0] in cards, name
