import copy
import json

import pytest

from bench.acceptance.gate_decisions import differences, main

SECRETS = ("Secret big topic", "Secret subtopic", "secret-file.pdf")
RESULT = {
    "failures": [],
    "decisions": {
        "apd": {
            "warm": {
                "accepted": False,
                "rejections": [[["Secret big topic"], "below_relevance_cutoff"]],
            },
            "passages": [
                [["secret-file.pdf", 1, "aaaa"], ["secret-file.pdf", 2, "bbbb"]],
                [["secret-file.pdf", 3, "cccc"]],
            ],
            "calls": [{"accepted": [0, 1], "rejected": [[2, "not_answerable_from_sources"]]}],
        },
        "passc": {"warm": {"accepted": True, "rejections": []}},
        "searches": {"reranked": [["h1", "h2"], ["h3", "h4"]]},
    },
}


def _reason(d):
    d["apd"]["warm"]["rejections"][0][1] = "no_passages"


def _course(d):
    del d["passc"]


def _passage(d):
    d["apd"]["passages"][0][1] = ["secret-file.pdf", 9, "dddd"]


def _handle(d):
    d["searches"]["reranked"][1].reverse()


def test_equal_runs_differ_in_nothing():
    assert differences(RESULT, copy.deepcopy(RESULT)) == []


@pytest.mark.parametrize(
    ("change", "line"),
    [
        (_reason, "apd.warm.rejections[0]"),
        (_course, "passc"),
        (_passage, "apd.passages[0]"),
        (_handle, "searches.reranked[1]"),
    ],
)
def test_one_change_gives_one_line_that_names_no_course_text(change, line):
    now = copy.deepcopy(RESULT)
    change(now["decisions"])
    found = differences(RESULT, now)
    assert found == [line]
    assert not any(secret in found[0] for secret in SECRETS)


def test_main_exits_1_on_a_difference_or_a_run_that_proves_nothing(tmp_path, capsys):
    changed = copy.deepcopy(RESULT)
    _handle(changed["decisions"])
    files = {
        "base": RESULT,
        "changed": changed,
        "failed": {**RESULT, "failures": ["too slow"]},
        "empty": {"failures": []},
    }
    paths = {}
    for name, result in files.items():
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(result))

    main([str(paths["base"]), str(paths["base"])])
    assert "11 of 11 decisions equal" in capsys.readouterr().out
    for other in ("changed", "failed", "empty"):
        with pytest.raises(SystemExit) as exc:
            main([str(paths["base"]), str(paths[other])])
        assert exc.value.code != 0
