"""The job table matches what each job's tests import and open."""

import ast
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from tests.architecture.test_ci_matrix import blocks
from tooling.ci_jobs import EVERYTHING, JOBS, PACKAGES, PY, covers, jobs_for

ROOT = Path(__file__).parents[2]
LOADABLE = ("tests", "bench", "tooling")
SHARED = "tests/conftest.py"
Function = ast.FunctionDef | ast.AsyncFunctionDef


def parsed(path: Path) -> ast.Module:
    return ast.parse(path.read_text("utf-8"))


def functions(tree: ast.Module) -> list[Function]:
    return [node for node in ast.walk(tree) if isinstance(node, Function)]


def fixtures(tree: ast.Module) -> set[str]:
    """The names of the fixtures a file defines."""
    found = set()
    for function in functions(tree):
        for decorator in function.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if isinstance(target, ast.Attribute) and target.attr == "fixture":
                found.add(function.name)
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


def named(tree: ast.AST, root: Path) -> set[Path]:
    """The files whose path from the root or `tests` is written out here, whole or joined with `/`.

    It finds what `opened` can't follow: a path from a loop, or joined to an imported root. Nothing
    finds a glob, an f-string, or a folder from a loop.
    """
    found = set()
    for node in ast.walk(tree):
        parts: list[str] = []
        while True:
            match node:
                case ast.BinOp(left=left, op=ast.Div(), right=ast.Constant(value=str(part))):
                    parts.insert(0, part)
                    node = left
                case ast.Constant(value=str(part)):
                    parts.insert(0, part)
                    break
                case _:
                    break
        path = "/".join(parts)
        if re.fullmatch(r"[\w.-]+(/[\w.-]+)*", path):
            # A bare name is too often a file of a made-up course.
            bases = (root, root / "tests") if "/" in path else (root,)
            found |= {base / path for base in bases if (base / path).is_file()}
    return found


def named_by_a_job(tree: ast.AST, root: Path) -> set[Path]:
    """Without the root's own files, whose names course fixtures share, and without the docs.

    For a doc, `docs_read` only checks that some job runs, not that this one does.
    """
    return {
        p for p in named(tree, root) if p.parent != root and not p.is_relative_to(root / "docs")
    }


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
    offered = fixtures(parsed(root / SHARED))
    own = fixtures(tree)
    closer = own
    conftest = root / file
    conftest = conftest.with_name("conftest.py")
    if conftest.is_file() and conftest != root / SHARED:
        closer = own | fixtures(parsed(conftest))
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
        found |= named_by_a_job(offered[name], shared.parents[1])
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
        for path in paths | opened(tree, root / file) | named_by_a_job(tree, root):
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


@pytest.mark.parametrize(
    "opening",
    [
        'for name in ("tests/b/data.txt",):\n    (ROOT / name).read_text()\n',
        'ROOT / "tests/b/data.txt"\n',
        'ROOT / "tests" / "b" / "data.txt"\n',
        'TESTS / "b" / "data.txt"\n',
        'for name in ("b/data.txt",):\n    (TESTS / name).read_text()\n',
    ],
)
def test_a_file_opened_from_a_loop_or_an_imported_root_counts(opening: str, tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "tests/a/test_x.py": f"from tests.helper import ROOT, TESTS\n{opening}",
            "tests/helper.py": "from pathlib import Path\nROOT = Path(__file__).parents[1]\n"
            'TESTS = ROOT / "tests"\n',
            "tests/b/data.txt": "",
        },
    )
    assert "tests/b/data.txt" in used(["tests/a/test_x.py"], tmp_path)[1]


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
    """The test files a job's block in ci.yml names, also through their folder."""
    names = set(re.findall(r"\btests/[\w/]+(?:\.py)?", blocks()[job]))
    files = {name for name in names if name.endswith(".py")}
    return sorted(files.union(python_files(*(names - files))))


def files_of(job: str) -> list[str]:
    if job.startswith("py ("):
        return python_files(PY[job.removeprefix("py (").removesuffix(")")][1])
    if job == "linux-sandbox":
        return [*named_in_ci(job), "tests/sandbox/follow_commands.py"]
    if job == "macos-models":
        return marked("models")
    if job == "macos":
        return marked("slow")
    return named_in_ci(job)


# `ui` runs no Python tests. The spec limits `browsers` to the page's own changes; `browser` covers
# the rest.
TESTED = [job for job in JOBS if job not in ("ui", "browsers")]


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


STARTING = re.compile(
    r"""Popen|create_subprocess|os\.exec|subprocess\.run|sys\.executable"""
    r"""|^if __name__ == "__main__\"""",
    re.MULTILINE,
)


def test_install_runs_when_a_process_starts_differently() -> None:
    """Only the clean install runs the processes as a student's install starts them."""
    sources = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--",
            "apps/*/src/*.py",
            "packages/*/src/*.py",
            "services/*/src/*.py",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    starts = [
        file
        for file in filter(None, sources)
        if Path(file).name == "__main__.py" or STARTING.search((ROOT / file).read_text("utf-8"))
    ]
    assert starts
    assert [file for file in starts if not covers(JOBS["install"][1], file)] == []


def docs_read(files: list[str], root: Path = ROOT) -> set[str]:
    """The docs these files open, and the folders of docs."""
    found: set[Path] = set()
    for file in files:
        tree = parsed(root / file)
        found |= opened(tree, root / file)
        # Elsewhere a bare `README.md` is a file of a made-up course.
        in_architecture = file.startswith("tests/architecture/")
        found |= {p for p in named(tree, root) if in_architecture or p.parent != root}
    return {
        path.relative_to(root).as_posix()
        for path in found
        if path.exists() and (path.suffix == ".md" or path.is_relative_to(root / "docs"))
    }


def test_a_doc_is_found_however_its_path_is_written(tmp_path: Path) -> None:
    root = "from pathlib import Path\nROOT = Path(__file__).parents[2]\n"
    write(
        tmp_path,
        {
            "tests/architecture/test_a.py": f'{root}ROOT / "ONE.md"\n',
            "tests/architecture/test_b.py": f'{root}for n in ("TWO.md",):\n    ROOT / n\n',
            "tests/architecture/test_c.py": f'{root}ROOT / "docs" / "x" / "three.md"\n',
            "tests/cli/test_d.py": 'folder / "FOUR.md"\n',
            **dict.fromkeys(["ONE.md", "TWO.md", "docs/x/three.md", "FOUR.md"], ""),
        },
    )
    files = [f"tests/architecture/test_{x}.py" for x in "abc"] + ["tests/cli/test_d.py"]
    assert docs_read(files, tmp_path) == {"ONE.md", "TWO.md", "docs/x/three.md"}


def test_a_doc_that_a_test_reads_runs_something() -> None:
    # The table's own tests name docs only as examples.
    examples = {f"tests/architecture/test_ci_{name}.py" for name in ("jobs", "table")}
    files = set(python_files("tests")) - examples
    docs = docs_read(sorted(files))
    assert {"AGENTS.md", "docs/v2/parity.md"} <= docs
    assert sorted(doc for doc in docs if not jobs_for([doc])) == []
