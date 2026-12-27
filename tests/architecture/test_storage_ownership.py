"""Grounding may read the subjects module's `materials` table, because a gate's last check and its
commit share a transaction. It never writes it. Likewise the table of indexes, which only the
subjects module and `infra/subject_db.py` write."""

import ast
import re
from pathlib import Path

SERVER = Path(__file__).parents[2] / "apps/server/src/groundly_server"
GROUNDING = SERVER / "modules/grounding"
WRITES = {"insert", "update", "delete"}
RAW_WRITE = re.compile(
    r"\b(INTO|UPDATE|DELETE\s+FROM)\s+[\"`\[]?(materials|index_outcomes)\b", re.IGNORECASE
)

RAW_INDEX_WRITE = re.compile(r"\b(INTO|UPDATE|DELETE\s+FROM)\s+[\"`\[]?indexes\b", re.IGNORECASE)


def _writes_materials(source: str) -> list[int]:
    """Lines that build a write on `materials_table`, as a function, as the table's method or
    as SQL text."""

    def is_materials(node: ast.AST) -> bool:
        tables = ("materials_table", "index_outcomes_table")
        return isinstance(node, ast.Name) and node.id in tables

    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and RAW_WRITE.search(str(node.value)):
            lines.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        target = [func.value] if isinstance(func, ast.Attribute) else []
        if name in WRITES and any(map(is_materials, [*target, *node.args])):
            lines.append(node.lineno)
    return lines


def test_grounding_only_reads_the_materials_table():
    files = sorted(GROUNDING.rglob("*.py"))
    assert any("materials_table" in f.read_text() for f in files)
    found = {f.name: lines for f in files if (lines := _writes_materials(f.read_text()))}
    assert not found, found


def test_the_check_sees_every_way_to_write():
    for write in (
        "insert(materials_table).values(a=1)",
        "sa.update(materials_table)",
        "conn.execute(delete(materials_table).where(x))",
        "materials_table.insert()",
        "conn.exec_driver_sql('UPDATE materials SET available = 0')",
        "conn.exec_driver_sql('INSERT INTO materials VALUES (1)')",
        "insert(index_outcomes_table).values(a=1)",
        "conn.exec_driver_sql('DELETE FROM index_outcomes')",
    ):
        assert _writes_materials(write) == [1], write
    assert _writes_materials("select(materials_table)") == []


def _writes_indexes(source: str) -> list[int]:
    """Lines that write the table of indexes. `activate` writes it too."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and RAW_INDEX_WRITE.search(str(node.value)):
            lines.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        target = [func.value] if isinstance(func, ast.Attribute) else []
        on_table = any(
            isinstance(n, ast.Name) and n.id == "indexes_table" for n in [*target, *node.args]
        )
        if name == "activate" or (name in WRITES and on_table):
            lines.append(node.lineno)
    return lines


def test_only_subjects_writes_the_table_of_indexes():
    owners = (SERVER / "modules/subjects", SERVER / "infra/subject_db.py")
    found = {
        f.relative_to(SERVER).as_posix(): lines
        for f in sorted(SERVER.rglob("*.py"))
        if not any(f.is_relative_to(o) for o in owners)
        and (lines := _writes_indexes(f.read_text()))
    }
    assert not found, found


def test_the_check_sees_a_write_of_an_index():
    for write in (
        "insert(indexes_table).values(a=1)",
        "conn.execute(delete(indexes_table))",
        "indexes_table.update()",
        "activate(conn, 'default')",
        "conn.exec_driver_sql('UPDATE indexes SET active = 1')",
    ):
        assert _writes_indexes(write) == [1], write
    assert _writes_indexes("select(indexes_table); index_name(conn)") == []
