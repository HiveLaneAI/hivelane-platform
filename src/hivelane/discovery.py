"""Compatibility facade for pilot clients; new features belong to modules."""

from hivelane.engines.reference.scoring import query_tokens as query_tokens
from hivelane.modules.board.service import Board
from hivelane.modules.matching.legacy import LegacyMatching


class Discovery:
    def __init__(self, database):
        self.matching = LegacyMatching(database)
        self.board = Board(database)

    def search(self, *args, **kwargs):
        return self.matching.search(*args, **kwargs)

    def feedback(self, *args, **kwargs):
        return self.matching.feedback(*args, **kwargs)

    def create_post(self, *args, **kwargs):
        return self.board.create_post(*args, **kwargs)

    def update_post(self, *args, **kwargs):
        return self.board.update_post(*args, **kwargs)

    def posts(self, *args, **kwargs):
        return self.board.posts(*args, **kwargs)
