"""Phase 6b acceptance: the saved v1 questions go through the shipped question gate with the real
models. Run as `uv run --locked python -m bench.question_gate`; exits 1 unless every bound holds.

The maps, questions and course materials stay on the student's machine (git ignores
bench/reference)."""

import argparse
import asyncio
import hashlib
import json
import platform
import random
import re
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastmcp import Client as McpClient
from groundly_client import Client
from groundly_contracts.api import TopicNode
from groundly_contracts.runtime import read_start

from bench.prepared import (
    COURSES,
    REFERENCE,
    add_home_argument,
    home_record,
    open_home,
    require_home,
)
from bench.retrieval.run import (
    RESULTS_DIR,
    _groundly_executable,
    _hardware_info,
    _index_facts,
    _stop_server,
    _temporary_groundly_home,
    add_preset_argument,
)
from bench.topic_gate import _paths

QUESTIONS = REFERENCE / "questions"
REAL_MINIMUM, NEW_MINIMUM, WRONG_MAXIMUM = 78, 19, 18
ROUNDS, WRONG_CALL = 5, 50
CALL_LIMIT_S, WAIT_LIMIT_S = 10.0, 5.0
UNANSWERABLE = "not_answerable_from_sources"
# Why a saved question counts as not accepted without being submitted.
NO_PASSAGE, NO_TOPIC = "no passage", "no topic"
SEARCHES = (
    "circular wait deadlock conditions",
    "OpenMP reduction clause",
    "cache coherence and false sharing",
    "MPI collective communication",
    "Amdahl's law speedup and efficiency",
)


def _prune(tree: list[dict], rejected: set[tuple[str, ...]], parent: tuple[str, ...] = ()) -> list:
    """The tree without the rejected topics (and what is under them)."""
    kept = []
    for topic in tree:
        path = (*parent, topic["title"])
        if path not in rejected:
            kept.append({**topic, "subtopics": _prune(topic["subtopics"], rejected, path)})
    return kept


def _leaves(topics: list[dict]) -> dict[str, str]:
    """Leaf title -> topic id, from `outline`'s topics."""
    found: dict[str, str] = {}
    for topic in topics:
        if topic["subtopics"]:
            found |= _leaves(topic["subtopics"])
        else:
            found[topic["title"]] = topic["id"]
    return found


def _empty_leaf(topics: list[dict]) -> str:
    for topic in topics:
        if topic["subtopics"]:
            try:
                return _empty_leaf(topic["subtopics"])
            except LookupError:
                continue
        elif topic["question_count"] == 0:
            return topic["id"]
    raise LookupError("every leaf holds questions")


def _decision(result: dict[str, Any]) -> dict[str, Any]:
    """What one submit_questions call decided, by the questions' places in it."""
    return {
        "accepted": [a["index"] for a in result["accepted"]],
        "rejected": [[r["index"], r["reason"]] for r in result["rejected"]],
    }


def _passages(topics: list[TopicNode]) -> list[list[list]]:
    """Each topic's passages, a topic before its subtopics, named without a title or a text."""
    found = []
    for topic in topics:
        found.append(
            [
                [s.relative_path, s.page, hashlib.sha256(s.text.encode()).hexdigest()[:16]]
                for s in topic.sources
            ]
        )
        found += _passages(topic.subtopics)
    return found


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


class Course:
    """One indexed course reached over MCP. `failed` holds the relative paths of the files
    that could not be read."""

    def __init__(
        self, mcp: McpClient, subject: str, folder: Path, failed: frozenset[str] = frozenset()
    ) -> None:
        self.mcp, self.subject, self.folder, self.failed = mcp, subject, folder, failed
        self.pages: dict[tuple[str, int | None], list[dict]] = {}
        self.source = ""
        self.calls: list[dict[str, Any]] = []  # every submit_questions decision, in order

    async def tool(self, name: str, **arguments: Any) -> Any:
        result = await self.mcp.call_tool(name, {"subject": self.subject, **arguments})
        return result.structured_content

    async def outline(self) -> dict[str, Any]:
        result = await self.mcp.call_tool("outline", {"subject": self.subject})
        return result.structured_content

    def _relative(self, file: str) -> str:
        if (self.folder / file).is_file():
            return file
        found = [p for p in self.folder.rglob(file) if p.is_file()]
        if len(found) != 1:
            raise SystemExit(f"{self.subject}: {file!r} matches {len(found)} files")
        return str(found[0].relative_to(self.folder))

    async def handle(self, cite: dict) -> str | None:
        """The passage of the cited file and page that shares the most words with the saved
        text; the whole file when the page is null. None when there is no passage."""
        relative = self._relative(cite["file"])
        if relative in self.failed:
            return None
        key = (relative, cite["page"])
        if key not in self.pages:
            uri = f"groundly://{self.subject}/{self.source}/{quote(relative, safe='/')}"
            if cite["page"] is not None:
                uri += f"#page={cite['page']}"
            result = await self.mcp.call_tool("get_page", {"uri": uri})
            self.pages[key] = result.structured_content["result"]
        chunks = self.pages[key]
        if not chunks:
            return None
        wanted = _words(cite["text"])
        return max(chunks, key=lambda c: len(wanted & _words(c["text"])))["handle"]

    async def handles(self, question: dict) -> list[str] | None:
        """One handle for each citation; None when any citation has no passage."""
        found = []
        for cite in question["cites"]:
            if (handle := await self.handle(cite)) is None:
                return None
            found.append(handle)
        return found

    def draft(self, question: dict, handles: list[str]) -> dict[str, Any]:
        return {
            "kind": question["kind"],
            "stem": question["stem"],
            "code": question["code"],
            "reference_answer": question["reference_answer"],
            "options": question["options"],
            "handles": handles,
        }

    async def submit(self, topic_id: str, drafts: list[dict]) -> tuple[dict[str, Any], float]:
        started = time.perf_counter()
        result = await self.mcp.call_tool(
            "submit_questions",
            {"subject": self.subject, "topic_id": topic_id, "questions": drafts},
        )
        elapsed = time.perf_counter() - started
        self.calls.append(_decision(result.structured_content))
        return result.structured_content, elapsed

    async def remove(self, result: dict[str, Any]) -> None:
        ids = [a["id"] for a in result["accepted"]]
        if ids:
            await self.mcp.call_tool(
                "remove_questions", {"subject": self.subject, "question_ids": ids}
            )


async def _accepted_tree(course: Course, tree: list[dict], out: dict[str, Any]) -> list[dict]:
    """Submit the map, drop what it rejects and submit again, which must be accepted."""
    first = await course.tool("submit_tree", tree=tree)
    rejected = {tuple(r["path"]) for r in first["rejections"]}
    pruned = _prune(tree, rejected)
    second = await course.tool("submit_tree", tree=pruned)
    out["map"] = {
        "topics": len(_paths(tree)),
        "dropped": len(rejected),
        "kept": len(_paths(pruned)),
        "accepted_after_drop": second["accepted"],
    }
    return pruned


async def _longest_wait(client: Client, course: Course, tree: list[dict]) -> dict[str, Any]:
    """Search again and again while the full map is checked; the longest one's wait."""
    check = asyncio.create_task(course.tool("submit_tree", tree=tree))
    waits: list[float] = []
    while not check.done():
        query = SEARCHES[len(waits) % len(SEARCHES)]
        started = time.perf_counter()
        await asyncio.to_thread(client.search, course.subject, query)
        waits.append(time.perf_counter() - started)
    await check
    return {"searches": len(waits), "longest_s": max(waits, default=0.0)}


def _tally(
    result: dict[str, Any], questions: list[dict], held: Counter[str] | None = None
) -> dict[str, Any]:
    """One call's counts. `held` counts, by reason, the questions that were not submitted."""
    held = held or Counter()
    return {
        "submitted": len(questions) + held.total(),
        "accepted": len(result["accepted"]),
        "rejected": Counter(r["reason"] for r in result["rejected"]) + held,
        "details": [r["detail"] for r in result["rejected"]][:5],
    }


def _merge(tallies: list[dict[str, Any]]) -> dict[str, Any]:
    reasons: Counter[str] = Counter()
    for t in tallies:
        reasons.update(t["rejected"])
    return {
        "submitted": sum(t["submitted"] for t in tallies),
        "accepted": sum(t["accepted"] for t in tallies),
        "rejected": dict(reasons),
        "details": [d for t in tallies for d in t["details"]][:10],
    }


async def _real(course: Course, questions: list[dict], topics: list[dict]) -> dict[str, Any]:
    """Each question to the leaf its file names, one call a topic."""
    leaves = _leaves(topics)
    by_topic: dict[str, list[dict]] = {}
    for q in questions:
        by_topic.setdefault(q["topic"], []).append(q)
    tallies = []
    for title, group in by_topic.items():
        held: Counter[str] = Counter()
        sent, drafts = [], []
        for q in group:
            if (handles := await course.handles(q)) is None:
                held[NO_PASSAGE] += 1
            elif title not in leaves:
                held[NO_TOPIC] += 1
            else:
                sent.append(q)
                drafts.append(course.draft(q, handles))
        result = {"accepted": [], "rejected": []}
        if drafts:
            result, _ = await course.submit(leaves[title], drafts)
        tallies.append(_tally(result, sent, held))
    return _merge(tallies)


async def _wrong(course: Course, questions: list[dict]) -> dict[str, Any]:
    """Each question with the citations of a random question of another topic, five rounds."""
    rng = random.Random(0)
    own = [await course.handles(q) for q in questions]
    rounds, tallies, last = [], [], []
    for _ in range(ROUNDS):
        drafts = []
        for q in questions:
            others = [
                handles
                for other, handles in zip(questions, own, strict=True)
                if other["topic"] != q["topic"] and handles is not None
            ]
            drafts.append(course.draft(q, rng.choice(others)))
        topic_id = _empty_leaf((await course.outline())["topics"])
        accepted = 0
        for start in range(0, len(drafts), WRONG_CALL):
            chunk = drafts[start : start + WRONG_CALL]
            result, _ = await course.submit(topic_id, chunk)
            accepted += len(result["accepted"])
            tallies.append(_tally(result, chunk))
            await course.remove(result)
        rounds.append(accepted)
        last = drafts
    topic_id = _empty_leaf((await course.outline())["topics"])
    first = last[:WRONG_CALL]
    result, _ = await course.submit(topic_id, first)
    await course.remove(result)
    _, timed = await course.submit(topic_id, first)
    merged = _merge(tallies)
    return {
        **merged,
        "per_round": rounds,
        "repeat_accepted": len(result["accepted"]),
        "timed_s": timed,
    }


async def _course(
    url: str, subject: str, folder: Path, out: dict[str, Any], failed: frozenset[str]
) -> None:
    tree = json.loads((REFERENCE / "topic-maps" / f"{subject}.json").read_text())
    real = json.loads((QUESTIONS / f"{subject}.json").read_text())
    async with McpClient(f"{url}/mcp", timeout=600) as mcp:
        course = Course(mcp, subject, folder, failed)
        pruned = await _accepted_tree(course, tree, out[subject])
        # Read before anything submits a map again.
        stored = await asyncio.to_thread(Client(url).tree, subject)
        out["decisions"][subject] = {"calls": course.calls, "passages": _passages(stored.topics)}
        if subject == "apd":
            out[subject]["wait"] = await _longest_wait(Client(url), course, tree)
        # Read after the wait: its check can store the map again, under new topic ids.
        outline = await course.outline()
        course.source = outline["sources"][0]["name"]
        out[subject]["real"] = await _real(course, real, outline["topics"])
        if subject == "apd":
            new = json.loads((QUESTIONS / "apd-new.json").read_text())
            out[subject]["new"] = await _real(course, new, outline["topics"])
            out[subject]["wrong"] = await _wrong(course, real)
        del pruned


def _measure(
    groundly_bin: str, out: dict[str, Any], preset: str, saved: Path | None = None
) -> None:
    for name in COURSES:
        if not (REFERENCE / f"{name}-materials").is_dir():
            raise SystemExit(f"missing bench/reference/{name}-materials")
    with _temporary_groundly_home() as (home, env, port):
        readings = open_home(groundly_bin, home, env, port, preset, saved)
        try:
            info = read_start()
            assert info is not None
            out["preset"], out["index_bytes"] = preset, {}
            if saved is not None:
                out["home"] = home_record(saved, readings)
            for name in COURSES:
                out["built_with"], out["index_bytes"][name] = _index_facts(home, name, preset)
            out["decisions"] = {}
            for name in COURSES:
                out[name] = {}
                folder, failed = REFERENCE / f"{name}-materials", readings[name].failed_files
                asyncio.run(_course(info.url, name, folder, out, failed))
                print(name, json.dumps(out[name], default=str)[:2000], flush=True)
            out["done"] = True
        finally:
            _stop_server(groundly_bin, env)


def run(preset: str, saved: Path | None = None) -> tuple[dict[str, Any], bool]:
    out: dict[str, Any] = {}
    try:
        _measure(_groundly_executable(), out, preset, saved)
    except OSError:
        # The temporary home can still be written to while the stopped server finishes; the
        # measurements are complete once `out` says so.
        if not out.get("done"):
            raise
    return _judge(out)


def _judge(out: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    apd, passc = out["apd"], out["passc"]
    real = _merge([apd["real"], passc["real"]])
    out["real_total"] = real
    failures = []
    for name in COURSES:
        if not out[name]["map"]["accepted_after_drop"]:
            failures.append(f"{name}: the map without its rejected topics was refused")
    if real["submitted"] != 80:
        failures.append(f"{real['submitted']} real questions were submitted, not 80")
    if real["accepted"] < REAL_MINIMUM:
        failures.append(f"{real['accepted']} of 80 real questions passed, needs {REAL_MINIMUM}")
    if set(real["rejected"]) - {UNANSWERABLE, NO_PASSAGE, NO_TOPIC}:
        failures.append(f"real rejections: {real['rejected']}")
    if apd["new"]["accepted"] < NEW_MINIMUM:
        failures.append(f"{apd['new']['accepted']} of 20 new questions passed")
    if apd["wrong"]["submitted"] != 350:
        failures.append(f"{apd['wrong']['submitted']} wrong citations were submitted, not 350")
    if apd["wrong"]["accepted"] > WRONG_MAXIMUM:
        failures.append(f"{apd['wrong']['accepted']} of 350 wrong citations passed")
    if apd["wrong"]["timed_s"] >= CALL_LIMIT_S:
        failures.append(f"the timed call took {apd['wrong']['timed_s']:.1f} s")
    if apd["wait"]["longest_s"] > WAIT_LIMIT_S:
        failures.append(f"a search waited {apd['wait']['longest_s']:.1f} s")
    out["failures"] = failures
    out["hardware"] = _hardware_info()
    out["platform"] = platform.platform()
    return out, not failures


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m bench.question_gate")
    add_preset_argument(ap)
    add_home_argument(ap)
    args = ap.parse_args(argv)
    require_home(args.preset, args.home)
    preset = args.preset
    result, ok = run(preset, args.home)
    apd, real = result["apd"], result["real_total"]
    print(f"real questions     {real['accepted']}/{real['submitted']}  rejected {real['rejected']}")
    print(f"new questions      {apd['new']['accepted']}/{apd['new']['submitted']}")
    print(
        f"wrong citations    {apd['wrong']['accepted']}/{apd['wrong']['submitted']}"
        f"  per round {apd['wrong']['per_round']}"
    )
    print(f"timed 50-question call  {apd['wrong']['timed_s']:.1f} s")
    print(
        f"longest search wait     {apd['wait']['longest_s']:.1f} s over "
        f"{apd['wait']['searches']} searches"
    )
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{stamp}-{preset}-question-gate.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    print(f"results written: {path}")
    for failure in result["failures"]:
        print(f"FAIL {failure}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
