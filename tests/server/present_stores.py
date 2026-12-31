"""The two stores a gate writes through, for tests that hold stored numbers: each takes them as
IDs of the course that is there."""

from groundly_server.modules.grounding.adapters import SqlMapStore, SqlQuestionStore

from tests.ids import present, present_tree


class PresentMaps(SqlMapStore):
    def __init__(self, database):
        super().__init__(database)
        self.database = database

    async def replace(self, subject, index, topics, *args, **kwargs):
        topics = present_tree(self.database._path(subject).parents[2], topics, subject)
        await super().replace(subject, index, topics, *args, **kwargs)


class PresentQuestions(SqlQuestionStore):
    def __init__(self, database):
        super().__init__(database)
        self.database = database

    async def add(self, subject, index, topic, checked):
        if isinstance(topic, int):
            topic = present(self.database._path(subject).parents[2], topic, subject)
        return await super().add(subject, index, topic, checked)

    async def remove(self, subject, ids):
        home = self.database._path(subject).parents[2]
        ids = [present(home, i, subject) if isinstance(i, int) else i for i in ids]
        await super().remove(subject, ids)
