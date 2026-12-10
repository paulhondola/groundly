"""In-memory stand-ins for Core's outbound ports."""

from groundly_server.modules.subjects import Material


class InMemorySubjectStore:
    def __init__(self) -> None:
        self.rows: dict[str, dict[tuple[str, str], Material]] = {}

    async def materials(self, subject: str) -> list[Material]:
        return sorted(
            self.rows.get(subject, {}).values(), key=lambda m: (m.source, m.relative_path)
        )

    async def save(self, subject: str, materials: list[Material]) -> None:
        rows = self.rows.setdefault(subject, {})
        for m in materials:
            rows[(m.source, m.relative_path)] = m

    async def set_available(
        self, subject: str, keys: list[tuple[str, str]], available: bool
    ) -> None:
        for key in keys:
            if m := self.rows.get(subject, {}).get(key):
                m.available = available
