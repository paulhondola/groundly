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
