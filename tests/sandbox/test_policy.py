import os
import re
import sys
from pathlib import Path

import pytest
from groundly_contracts.sandbox import LaunchRequest
from groundly_sandbox import policy


def launch(**kwargs) -> LaunchRequest:
    return LaunchRequest(
        **{"argv": ["/bin/sh"], "env": {}, "read": [], "write": [], "deny": []} | kwargs
    )


@pytest.fixture
def home(tmp_path) -> Path:
    path = tmp_path.resolve() / "users" / "me"
    (path / ".groundly" / "models").mkdir(parents=True)
    return path


@pytest.mark.parametrize("kind", ["read", "write"])
@pytest.mark.parametrize(
    "allowance",
    [
        "/",
        "{home}",
        "{parent}",
        "relative/path",
        "{home}/.groundly/models",
        "{home}/.groundly",
        "{inside}",
    ],
)
def test_an_allowance_that_opens_the_home_is_refused(home, tmp_path, kind, allowance):
    # A Groundly home outside the user's home, so that only the "contains it" rule can refuse.
    outside = tmp_path.resolve() / "data" / "groundly"
    outside.mkdir(parents=True)
    path = allowance.format(home=home, parent=home.parent, inside=outside.parent)
    with pytest.raises(policy.Refused, match=re.escape(path)):
        policy.check(launch(**{kind: [path]}), home, [home / ".groundly", outside])


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "darwin", reason="F_GETPATH is macOS only")
@pytest.mark.parametrize("kind", ["read", "write"])
@pytest.mark.parametrize("folder", ["", ".groundly"])
def test_an_allowance_spelled_in_another_case_is_refused(home, folder, kind):
    # Seatbelt opens a folder under any spelling, so the check must compare the one on disk.
    other = home.parent / "ME" / folder.upper()
    if not other.exists():
        pytest.skip("this volume is case-sensitive")
    with pytest.raises(policy.Refused):
        policy.check(launch(**{kind: [str(other)]}), home, [home / ".groundly"])


@pytest.mark.parametrize("target", ["{home}", "{home}/.groundly", "{home}/.groundly/models"])
def test_a_link_at_a_written_name_does_not_refuse_the_launch(home, tmp_path, target):
    """A run can leave one; the profile does not follow it, so it opens nothing."""
    link = tmp_path / "state"
    link.symlink_to(target.format(home=home))
    policy.check(launch(write=[str(link)]), home, [home / ".groundly"])


def test_a_written_link_inside_a_closed_folder_is_refused(home, tmp_path):
    link = home / ".groundly" / "state"
    link.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(policy.Refused, match=re.escape(str(link))):
        policy.check(launch(write=[str(link)]), home, [home / ".groundly"])


def test_an_argv_that_is_not_absolute_is_refused(home):
    with pytest.raises(policy.Refused, match="sh"):
        policy.check(launch(argv=["sh"]), home, [])


def test_a_relative_denial_is_refused(home):
    # Resolved against the service's folder it would close some other place and report success.
    with pytest.raises(policy.Refused, match="course"):
        policy.check(launch(deny=["course"]), home, [])


def test_a_symlink_into_the_groundly_home_is_refused(home, tmp_path):
    link = tmp_path / "innocent"
    link.symlink_to(home / ".groundly" / "models")
    with pytest.raises(policy.Refused, match="innocent"):
        policy.check(launch(read=[str(link)]), home, [home / ".groundly"])


def test_a_denied_folder_inside_an_allowance_is_denied_and_not_refused(home, tmp_path):
    course = home / "work" / "course"
    course.mkdir(parents=True)
    request = launch(read=[str(home / "work")], deny=[str(course), "/"])
    policy.check(request, home, [home / ".groundly"])
    text = policy.seatbelt_profile(request, home, tmp_path)
    assert f'(deny file-read* file-write* (subpath "{course}")' in text


def test_closed_folders_are_written_with_the_last_denials(home, tmp_path):
    request = policy.closing(launch(deny=["/opt/course"]), [home / ".groundly"])
    assert request.deny == ["/opt/course", str(home / ".groundly")]
    last = [line for line in policy.seatbelt_profile(request, home, tmp_path).splitlines()]
    denials = next(line for line in last if "/opt/course" in line)
    assert str(home / ".groundly") in denials
    assert last.index(denials) > max(i for i, line in enumerate(last) if "(allow file-" in line)


def test_a_folder_placeholder_in_the_environment_is_filled(tmp_path):
    env = policy.environment(launch(env={"CLAUDE_CODE_TMPDIR": "{folder}/x"}), tmp_path)
    assert env["CLAUDE_CODE_TMPDIR"] == f"{tmp_path}/x"


def test_a_written_name_takes_no_other_suffix(home, tmp_path):
    state = home / "state"
    text = policy.seatbelt_profile(launch(write=[str(state)]), home, tmp_path)
    line = next(
        x for x in text.splitlines() if x.startswith("(allow file-write*") and str(state) in x
    )
    pattern = re.search(r'\(regex "(.*)"\)', line).group(1).replace("\\\\", "\\")
    for sibling in (".lock", ".tmp.12.34"):
        assert re.match(pattern, f"{state}{sibling}")
    for other in ("x", "-x", "/x", ".d/x"):
        assert not re.match(pattern, f"{state}{other}")


def test_a_written_link_is_not_followed(home, tmp_path):
    """A run can leave a link where it may write; the next launch must not open its target."""
    real = tmp_path.resolve() / "real"
    real.mkdir()
    link = home / "state"
    link.symlink_to(real)
    text = policy.seatbelt_profile(launch(write=[str(link)]), home, tmp_path)
    assert str(real) not in text


def test_a_linked_allowance_is_written_as_its_real_path(home, tmp_path):
    real = tmp_path.resolve() / "real-config"
    real.mkdir()
    link = home / ".claude"
    link.symlink_to(real)
    (real / "state").mkdir()
    # A program reached through no link: /bin/sh is one on some hosts, and joins the same rule.
    request = launch(argv=[str(real / "tool")], write=[str(link / "state")])
    text = policy.seatbelt_profile(request, home, tmp_path)
    assert f'(allow file-write* (subpath "{real}/state"))' in text
    assert f'(subpath "{link}' not in text
    # The link itself can be followed, and nothing more.
    assert f'(allow file-read* (literal "{link}"))' in text


@pytest.mark.parametrize("name", ['a"b) (allow default', "back\\slash"])
@pytest.mark.parametrize("key", ["read", "write", "deny"])
def test_a_folder_name_cannot_add_a_rule(home, tmp_path, name, key):
    folder = tmp_path.resolve() / name
    folder.mkdir()
    text = policy.seatbelt_profile(launch(**{key: [str(folder)]}), home, tmp_path)
    escaped = str(folder).replace("\\", "\\\\").replace('"', '\\"')
    assert f'"{escaped}"' in text
    # With every string removed, no rule is left that the request's name wrote.
    bare = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
    assert bare.count("(allow default)") == 1
    assert '"' not in bare.replace('""', "")


def test_a_written_file_takes_its_temporary_siblings(home, tmp_path):
    present = home / 'a"b.json'
    present.write_text("{}")
    absent = home / ".claude.json"
    text = policy.seatbelt_profile(launch(write=[str(present), str(absent)]), home, tmp_path)
    for path in (present, absent):
        pattern = "^" + re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", str(path))
        pattern += r"(\.[^/]*)?$"
        quoted = pattern.replace("\\", "\\\\").replace('"', '\\"')
        for operation in ("file-read*", "file-write*"):
            line = next(
                x for x in text.splitlines() if x.startswith(f"(allow {operation} (literal")
            )
            assert f'(regex "{quoted}")' in text, line


def test_denials_come_after_every_allowance(home, tmp_path):
    request = launch(read=["/opt/a"], write=["/opt/b"], deny=["/opt/a/c"])
    lines = policy.seatbelt_profile(request, home, tmp_path).splitlines()
    denial = next(i for i, line in enumerate(lines) if "/opt/a/c" in line)
    assert denial > max(i for i, line in enumerate(lines) if line.startswith("(allow file-"))


def test_nothing_is_writable_but_the_write_paths_and_the_run_folder(home, tmp_path):
    lines = policy.seatbelt_profile(launch(read=["/opt/a"]), home, tmp_path).splitlines()
    assert "(deny file-write*)" in lines
    writes = [line for line in lines if line.startswith("(allow file-write*")]
    assert len(writes) == 1 and "/opt/a" not in writes[0]  # the /dev nodes


SERVICE_RULES = [
    "(deny mach-lookup)",
    "(allow mach-lookup",
    '  (global-name "com.apple.system.opendirectoryd.libinfo")',
    '  (global-name "com.apple.SecurityServer")',
    '  (global-name "com.apple.securityd.xpc")',
    '  (global-name "com.apple.trustd.agent")',
    '  (global-name "com.apple.TrustEvaluationAgent"))',
    "(deny mach-register)",
    "(deny lsopen)",
    "(deny appleevent-send)",
    "(deny job-creation)",
    "(deny user-preference*)",
    "(deny signal)",
    "(allow signal (target same-sandbox))",
    "(deny process-info*)",
    "(allow process-info* (target same-sandbox))",
    '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))',
]


def test_the_profile_ends_with_the_service_rules(home, tmp_path):
    # The last rule that matches wins, so nothing a launch names may follow these.
    request = launch(read=["/opt/a"], write=["/opt/b"], deny=["/opt/a/c"])
    lines = policy.seatbelt_profile(request, home, tmp_path).splitlines()
    assert lines[-len(SERVICE_RULES) :] == SERVICE_RULES


def test_an_empty_list_writes_no_rule(home, tmp_path):
    # A Seatbelt rule with no filter covers everything: `(allow file-read*)` opens the disk.
    text = policy.seatbelt_profile(launch(), home, tmp_path)
    for bare in ("(allow file-read*)", "(allow file-write*)", "(deny file-read* file-write*)"):
        assert bare not in text


def test_the_environment_is_built_from_the_allowlist(monkeypatch, home, tmp_path):
    for name in ("GROUNDLY_RAG_TOKEN", "GROUNDLY_SANDBOX_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("LANG", "C")
    env = policy.environment(launch(env={"MINE": "1"}), tmp_path)
    assert set(env) <= {*policy.BASE_ENV, "MINE", "TMPDIR"}
    assert env["LANG"] == "C" and env["PATH"] == os.environ["PATH"]
    assert env["TMPDIR"] == str(tmp_path)
    with pytest.raises(policy.Refused, match="GROUNDLY_X"):
        policy.check(launch(env={"GROUNDLY_X": "1"}), home, [])


@pytest.mark.parametrize("closed_by", ["closed", "deny"])
@pytest.mark.parametrize(
    "folder, read, opened",
    [
        ("{a}/read/course", "{a}/read", None),
        ("{a}/course", "{a}/course/read", None),
        ("{a}/course", "{a}/course", None),
        ("{a}/course", "{a}/link", None),
        ("{a}/link", "{a}/course", None),
        ("{a}/usr/course", None, "{a}/usr"),
    ],
    ids=["folder-inside", "path-inside", "same", "path-links-in", "folder-linked", "opened"],
)
def test_a_closed_folder_and_an_opened_path_may_not_contain_one_another(
    tmp_path, closed_by, folder, read, opened
):
    a = tmp_path.resolve()
    (a / "course").mkdir()
    (a / "link").symlink_to(a / "course")
    folder = folder.format(a=a)
    path = (read or opened).format(a=a)
    request = launch(read=[path] if read else [], deny=[folder] if closed_by == "deny" else [])
    with pytest.raises(policy.Refused) as refused:
        policy.linux(
            request, [Path(folder)] if closed_by == "closed" else [], [path] if opened else []
        )
    assert (
        str(refused.value) == f"{folder} must stay closed to a run, but the run would open {path}"
    )


def test_the_closed_folder_is_named_within_two_hundred_characters():
    folder = "/a/" + "c" * 147
    with pytest.raises(policy.Refused) as refused:
        policy.linux(launch(read=[folder + "/" + "o" * 150]), [Path(folder)], [])
    assert folder in str(refused.value)[:200]


def test_linux_opens_nothing_for_writing():
    with pytest.raises(policy.Refused, match="/a/state"):
        policy.linux(launch(write=["/a/state"]), [], [])


@pytest.mark.parametrize("opened", ["/a/other", "/a/course-2", "/a/cours"])
def test_folders_side_by_side_are_allowed(opened):
    policy.linux(launch(read=[opened]), [Path("/a/course")], [opened])
    policy.linux(launch(read=["/a/course"], deny=[opened]), [], [])


@pytest.mark.parametrize("judge", ["check", "linux", "seatbelt_profile"])
def test_each_path_is_noted_before_it_is_looked_at(home, tmp_path, monkeypatch, judge):
    """A folder that hangs is named by the last path noted."""
    closed, denied, read, opened = (str(tmp_path.resolve() / n) for n in "cdro")
    seen: list[tuple[str, str]] = []
    real = policy._real

    def recorded(path):
        seen.append(("real", str(path)))
        return real(path)

    monkeypatch.setattr(policy, "_real", recorded)
    target = os.path.join(read, "file")
    request = launch(read=[read], deny=[denied], links={"a": target})

    def note(path):
        seen.append(("note", path))

    if judge == "check":
        policy.check(request, home, [Path(closed)], note=note)
        looked = [closed, read, target]
    elif judge == "linux":
        policy.linux(request, [Path(closed)], [opened], note=note)
        looked = [closed, denied, read, opened]
    else:
        policy.seatbelt_profile(request, home, tmp_path, note=note)
        looked = [denied, read]
    for path in looked:
        assert ("note", path) in seen[: seen.index(("real", path))], path


_OUTSIDE_NAME = "a link's name must lie in the run's folder"
_RUNS_NAME = "this name belongs to the run"
_BEHIND = "a link may not lie behind another link"
_UNOPENED = "a link may only lead to what the launch opens"


@pytest.fixture
def opened(tmp_path) -> Path:
    """An opened folder, a written one, one beside the opened one that shares its prefix, and a
    link in the opened folder that leads out of it."""
    root = tmp_path.resolve() / "x"
    for name in ("opened", "opened-2", "written", "elsewhere"):
        (root / name).mkdir(parents=True)
    (root / "opened" / "out").symlink_to(root / "elsewhere")
    return root


@pytest.mark.parametrize(
    "names, target, refused, message",
    [
        *(
            ([name], "{x}/opened/f", name, _OUTSIDE_NAME)
            for name in ("", ".", "..", "../x", "/x", "a/../b", "a//b", "a/", "./a", "a\0b")
        ),
        *(
            ([name], "{x}/opened/f", name, _RUNS_NAME)
            for name in ("mcp.sock", "mcp.sock/x", "MCP.SOCK", "Mcp.sock/x")
        ),
        (["a", "a/b"], "{x}/opened/f", "a/b", _BEHIND),
        (["a/b/c", "a"], "{x}/opened/f", "a/b/c", _BEHIND),
        (["a"], "relative/path", "relative/path", "a path must be absolute"),
        (["a"], "{x}/written/f", "{x}/written/f", _UNOPENED),
        (["a"], "{x}/opened-2", "{x}/opened-2", _UNOPENED),
        (["a"], "{x}/opened/out", "{x}/opened/out", _UNOPENED),
    ],
)
def test_a_link_outside_the_rules_is_refused(home, opened, names, target, refused, message):
    request = launch(
        read=[str(opened / "opened")],
        write=[str(opened / "written")],
        links=dict.fromkeys(names, target.format(x=opened)),
    )
    with pytest.raises(policy.Refused) as raised:
        policy.check(request, home, [])
    assert str(raised.value) == f"{refused.format(x=opened)}: {message}"


def test_a_link_to_an_opened_path_passes(home, opened):
    file = opened / "elsewhere" / "file"
    links = {"a": str(file), "b/c": str(opened / "opened" / "f"), "ab": str(file)}
    policy.check(launch(read=[str(file), str(opened / "opened")], links=links), home, [])
