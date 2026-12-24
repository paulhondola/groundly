"""Grounding may read the subjects module's `materials` table, because a gate's last check and its
commit share a transaction. It never writes it."""

import ast
import re
from pathlib import Path

GROUNDING = Path(__file__).parents[2] / "apps/server/src/groundly_server/modules/grounding"
WRITES = {"insert", "update", "delete"}
RAW_WRITE = re.compile(
    r"\b(INTO|UPDATE|DELETE\s+FROM)\s+[\"`\[]?(materials|index_outcomes)\b", re.IGNORECASE
)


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
