"""In-memory stand-ins for Core's outbound ports."""

from groundly_server.modules.subjects import Material


class InMemorySubjectStore:
    def __init__(self) -> None:
        self.materials: dict[str, list[Material]] = {}

    def exists(self, subject: str) -> bool:
        return subject in self.materials

    async def sources(self, subject: str) -> dict[str, str | None]:
        return {m.relative_path: m.source_path for m in self.materials.get(subject, [])}

    async def save_materials(self, subject: str, materials: list[Material]) -> None:
        rows = {m.relative_path: m for m in self.materials.get(subject, [])}
        rows.update({m.relative_path: m for m in materials})
        self.materials[subject] = sorted(rows.values(), key=lambda m: m.relative_path)
