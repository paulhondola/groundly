"""The job table matches what each job's tests import and open."""

import ast
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from tooling.ci_jobs import EVERYTHING, JOBS, PACKAGES, PY, covers, jobs_for

ROOT = Path(__file__).parents[2]
LOADABLE = ("tests", "bench", "tooling")
SHARED = "tests/conftest.py"
Function = ast.FunctionDef | ast.AsyncFunctionDef


def parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text("utf-8"))


def functions(tree: ast.Module) -> list[Function]:
    return [node for node in ast.walk(tree) if isinstance(node, Function)]


def fixtures(tree: ast.Module) -> dict[str, bool]:
    """The fixtures a file defines, each with whether it is `autouse`."""
    found = {}
    for function in functions(tree):
        for decorator in function.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            target = call.func if call else decorator
            if isinstance(target, ast.Attribute) and target.attr == "fixture":
                keywords = call.keywords if call else []
                found[function.name] = any(k.arg == "autouse" for k in keywords)
    return found


def imported(tree: ast.Module) -> set[str]:
    """Every module name an import may mean, at any depth in the file."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def opened(tree: ast.Module, file: Path, within: ast.AST | None = None) -> set[Path]:
    """The paths the code `within` a module builds from `Path(__file__)`, also through a constant.

    A path only compared with `is_relative_to` isn't opened.
    """
    constants: dict[str, Path] = {}

    def value(node: ast.expr) -> Path | None:
        match node:
            case ast.Name(id=name):
                return constants.get(name)
            case ast.Call(func=ast.Name(id="Path"), args=[ast.Name(id="__file__")]):
                return file
            case ast.Call(func=ast.Attribute(value=base, attr="resolve")):
                return value(base)
            case ast.Call(
                func=ast.Attribute(value=base, attr="with_name"),
                args=[ast.Constant(value=str(name))],
            ):
                path = value(base)
                return path.with_name(name) if path else None
            case ast.Attribute(value=base, attr="parent"):
                path = value(base)
                return path.parent if path else None
            case ast.Subscript(
                value=ast.Attribute(value=base, attr="parents"),
                slice=ast.Constant(value=int(number)),
            ):
                path = value(base)
                return path.parents[number] if path else None
            case ast.BinOp(left=base, op=ast.Div(), right=ast.Constant(value=str(part))):
                path = value(base)
                return path / part if path else None
        return None

    for node in ast.walk(tree):
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=expression):
                if path := value(expression):
                    constants[name] = path

    found = set()
    todo: list[ast.AST] = [within or tree]
    while todo:
        node = todo.pop()
        match node:
            case ast.Call(func=ast.Attribute(attr="is_relative_to")):
                continue
        path = value(node) if isinstance(node, ast.expr) else None
        if path:
            found.add(path)  # the whole expression; its parts are only steps towards it
        else:
            todo.extend(ast.iter_child_nodes(node))
    return found


def module_files(name: str, root: Path) -> list[str]:
    """The file of an imported module under `LOADABLE`, if it is one."""
    path = name.replace(".", "/")
    if path.split("/")[0] not in LOADABLE:
        return []
    return [f for f in (f"{path}.py", f"{path}/__init__.py") if (root / f).is_file()]


def asked_of_the_shared_conftest(tree: ast.Module, file: str, root: Path) -> set[str]:
    """Its fixtures that a test or fixture here asks for by name."""
    if not (root / SHARED).is_file():
        return set()
    offered = {name for name, autouse in fixtures(parsed(root / SHARED)).items() if not autouse}
    own = fixtures(tree)
    closer = set(own)
    conftest = root / file
    conftest = conftest.with_name("conftest.py")
    if conftest.is_file() and conftest != root / SHARED:
        closer |= set(fixtures(parsed(conftest)))
    asked = {
        argument.arg
        for function in functions(tree)
        if function.name.startswith("test_") or function.name in own
        for argument in function.args.args + function.args.kwonlyargs
    }
    return asked & offered - closer


def opened_by_fixtures(asked: set[str], shared: Path) -> set[Path]:
    """What the asked fixtures open, and the fixtures they ask for in turn."""
    tree = parsed(shared)
    offered = {f.name: f for f in functions(tree) if f.name in fixtures(tree)}
    found: set[Path] = set()
    seen: set[str] = set()
    todo = list(asked)
    while todo:
        name = todo.pop()
        if name in seen or name not in offered:
            continue
        seen.add(name)
        todo += [argument.arg for argument in offered[name].args.args]
        found |= opened(tree, shared, within=offered[name])
    return found


def with_dependencies(packages: set[str], root: Path) -> set[str]:
    found: set[str] = set()
    todo = list(packages)
    while todo:
        name = todo.pop()
        if name in found:
            continue
        found.add(name)
        project = root / PACKAGES.get(name, name) / "pyproject.toml"
        if project.is_file():
            dependencies = tomllib.loads(project.read_text())["project"]["dependencies"]
            todo += [m[1] for d in dependencies if (m := re.match(r"groundly-(\w+)", d))]
    return found


def used(files: list[str], root: Path = ROOT) -> tuple[set[str], set[str]]:
    """The packages and the repository files these test files need."""
    packages: set[str] = set()
    needed: set[str] = set()
    walked: set[str] = set()
    todo = list(files)
    while todo:
        file = todo.pop()
        needed.add(file)
        if file in walked or not file.endswith(".py"):
            continue
        walked.add(file)
        tree = parsed(root / file)
        for name in imported(tree):
            if name.startswith("groundly_"):
                packages.add(name.split(".")[0].removeprefix("groundly_"))
            todo += module_files(name, root)
        conftest = Path(file).with_name("conftest.py").as_posix()
        if conftest != SHARED and (root / conftest).is_file():
            todo.append(conftest)
        paths: set[Path] = set()
        if asked := asked_of_the_shared_conftest(tree, file, root):
            todo.append(SHARED)
            paths = opened_by_fixtures(asked, root / SHARED)
        if file == SHARED:
            # What a fixture opens counts for the files that ask for it, not for every importer.
            own = fixtures(tree)
            tree.body = [n for n in tree.body if not (isinstance(n, Function) and n.name in own)]
        for path in paths | opened(tree, root / file):
            if path not in (root, root / "tests") and path.is_relative_to(root) and path.exists():
                todo.append(path.relative_to(root).as_posix())
    return with_dependencies(packages, root), needed


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def test_a_helper_brings_its_packages(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "tests/a/test_x.py": "from tests.helper import thing\n",
            "tests/helper.py": "def thing():\n    import groundly_rag\n",
        },
    )
    assert "rag" in used(["tests/a/test_x.py"], tmp_path)[0]


def test_a_file_opened_by_path_counts(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "tests/a/test_x.py": (
                "from pathlib import Path\n"
                "TESTS = Path(__file__).parents[1]\n"
                'STUB = [str(TESTS / "rag" / "stub.py")]\n'
            ),
            "tests/rag/stub.py": "",
        },
    )
    assert "tests/rag/stub.py" in used(["tests/a/test_x.py"], tmp_path)[1]


def test_the_shared_conftest_counts_only_when_used(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            SHARED: "import pytest\n\n\n@pytest.fixture\ndef core():\n    pass\n",
            "tests/a/test_without.py": "def test_a():\n    pass\n",
            "tests/a/test_with.py": "def test_a(core):\n    pass\n",
        },
    )
    assert SHARED not in used(["tests/a/test_without.py"], tmp_path)[1]
    assert SHARED in used(["tests/a/test_with.py"], tmp_path)[1]


def test_what_a_shared_fixture_opens_counts_for_those_who_ask(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            SHARED: (
                "from pathlib import Path\n"
                "import pytest\n"
                "TESTS = Path(__file__).parent\n\n\n"
                "@pytest.fixture\n"
                "def inner():\n"
                '    return TESTS / "rag" / "data.txt"\n\n\n'
                "@pytest.fixture\n"
                "def outer(inner):\n"
                "    return inner\n"
            ),
            "tests/rag/data.txt": "",
            "tests/a/test_without.py": "def test_a():\n    pass\n",
            "tests/a/test_with.py": "def test_a(outer):\n    pass\n",
        },
    )
    assert "tests/rag/data.txt" not in used(["tests/a/test_without.py"], tmp_path)[1]
    assert "tests/rag/data.txt" in used(["tests/a/test_with.py"], tmp_path)[1]


def python_files(*folders: str) -> list[str]:
    return [p.relative_to(ROOT).as_posix() for f in folders for p in (ROOT / f).rglob("*.py")]


def suite_files() -> list[str]:
    return [p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("test_*.py")]


def marked(marker: str) -> list[str]:
    """The test files that use `pytest.mark.<marker>`."""
    return [
        file
        for file in suite_files()
        if any(
            isinstance(node, ast.Attribute)
            and node.attr == marker
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "mark"
            for node in ast.walk(parsed(ROOT / file))
        )
    ]


def named_in_ci(job: str) -> list[str]:
    """The test files a job's block in ci.yml names."""
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    block = re.search(rf"^  {job}:\n((?:    .*\n|\n)+)", ci, re.MULTILINE)
    assert block, job
    return sorted(set(re.findall(r"tests/[\w/]+\.py", block[1])))


def files_of(job: str) -> list[str]:
    if job.startswith("py ("):
        return python_files(PY[job.removeprefix("py (").removesuffix(")")][1])
    if job in ("browser", "web"):
        return python_files(f"tests/{job}")
    if job == "workspace":
        return python_files("tests/bench", "tests/integration", "tests/e2e", "tests/security")
    if job == "windows":
        return named_in_ci(job)
    if job == "linux-sandbox":
        return [*named_in_ci(job), "tests/sandbox/follow_commands.py"]
    if job == "macos-models":
        return marked("models")
    assert job == "macos", job
    return marked("slow")


# `ui` and `factory` run no Python tests.
TESTED = [job for job in JOBS if job not in ("ui", "factory")]


@pytest.mark.parametrize("job", TESTED)
def test_a_job_lists_every_package_its_tests_use(job: str) -> None:
    assert used(files_of(job))[0] - set(JOBS[job][0].split()) == set()


@pytest.mark.parametrize("job", TESTED)
def test_a_job_lists_every_file_its_tests_need(job: str) -> None:
    files = used(files_of(job))[1]
    listed = f"{JOBS[job][1]} {EVERYTHING}"
    assert sorted(file for file in files if not covers(listed, file)) == []


def test_every_package_is_in_the_table() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert set(PACKAGES.values()) == set(project["tool"]["uv"]["workspace"]["members"])


def test_every_test_folder_has_a_job() -> None:
    folders = {file.split("/")[1] for file in suite_files() if file.count("/") > 1}
    for folder in sorted(folders - {"architecture"}):
        jobs = jobs_for([f"tests/{folder}/test_new.py"])
        assert jobs not in ({*JOBS, "quick"}, {"quick"}), folder


def test_a_doc_that_a_test_reads_runs_something() -> None:
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    tracked = set(listing.stdout.split("\0"))
    docs = {
        node.value
        for file in suite_files()
        for node in ast.walk(parsed(ROOT / file))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "/" in node.value
        and node.value.endswith(".md")
        and node.value in tracked
    }
    assert docs
    assert sorted(doc for doc in docs if not jobs_for([doc])) == []
