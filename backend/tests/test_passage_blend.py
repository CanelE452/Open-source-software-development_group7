import math

import pytest

from backend.app.search import SearchEngine
from backend.app.api.sqlite_search import SQLiteSearchBackend
from backend.app.search.engine import SemanticIndex
from backend.app.search.passages import InputWindow
from backend.app.storage import Issue, SQLiteRepository


def test_two_peaks_and_negative_and_single_and_ties():
    rows = [(1, None), (1, None), (2, None), (2, None), (4, None), (3, None), (5, None), (5, None)]
    vectors = [[s, math.sqrt(1-s*s)] for s in (.81, .21, .78, .76, -.9, -.9, -.6, -.2)]
    index = SemanticIndex((), rows, vectors, 2, False)
    assert [n for n, _ in index.rank([[1, 0]])[0]] == [1, 2, 5, 3, 4]
    index.blend = True
    scores, _ = index.rank([[1, 0]])
    assert [n for n, _ in scores] == [2, 1, 5, 3, 4]
    assert dict(scores) == pytest.approx({1: .66, 2: .775, 5: -.3, 3: -.9, 4: -.9})


def test_independent_query_windows():
    index = SemanticIndex((), [(1, None), (1, None), (1, None)], [[1, 0], [0, 1], [-1, 0]], 2, True)
    assert index.rank([[1, 0], [0, 1]])[0] == [(1, .75)]


class Fixed:
    model_id = "local"
    model_revision = "a" * 40

    def encode(self, texts):
        vectors = []
        for text in texts:
            raw = text.removeprefix("passage: ").removeprefix("query: ")
            value = 1 if raw == "문제" or "Who can help?" in raw else .8 if "OOM" in raw else .6
            vectors.append([value, math.sqrt(1 - value**2)])
        return vectors


def test_duplicate_location_and_real_overlap(monkeypatch):
    original = InputWindow.ranking_documents
    def replay(self, issue):
        for row in original(self, issue):
            yield row
            yield row
    monkeypatch.setattr(InputWindow, "ranking_documents", replay)
    with SQLiteRepository(":memory:") as db:
        db.save_snapshot("o/r", [Issue(1, "Test", "OOM " * 320)])
        engine = SearchEngine(db, Fixed(), blend=True)
        engine.search("o/r", "문제 " * 250, method="semantic")
        ix = engine.semantic_index
        assert len(ix.passages) == 4
        assert ix.passages[1][1].end > ix.passages[2][1].start


def test_blend_preserves_excerpt_and_separates_cached_index():
    with SQLiteRepository(":memory:") as db:
        db.save_snapshot("o/r", [Issue(1, "Bug", "### Who can help?\n\n### Actual behavior\n\nOOM")])
        engine = SearchEngine(db, Fixed())
        assert engine.search("o/r", "문제", method="semantic").results[0].score == 1
        old = engine.semantic_index
        engine.blend = True
        item, = engine.search("o/r", "문제", method="semantic").results
        assert item.evidence.excerpt == "OOM"
        assert item.score == pytest.approx(.95) and item.score_type == "passage_blend"
        assert engine.semantic_index.key != old.key
        assert engine.configuration["semantic"]["passage_score"] == "blend"


@pytest.mark.parametrize("model,score", [("minilm", "blned"), ("e5", "blend"), ("minilm", "")])
def test_invalid_setting(tmp_path, model, score):
    with pytest.raises(ValueError, match="ISSUE_FINDER_PASSAGE_SCORE"):
        SQLiteSearchBackend(tmp_path/"db", model, score)

