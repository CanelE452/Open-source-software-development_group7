import pytest

from backend.app.api.sqlite_search import SQLiteSearchBackend
from backend.app.schemas.search import SearchRequest
from backend.app.search.fusion import fuse
from backend.app.storage import Issue, SQLiteRepository


def test_depth_duplicates_and_cross_repository():
    a = [("x/r",1),("x/r",1)]+[("x/r",n) for n in range(2,22)]
    b = [("y/r",n) for n in range(1,9)]
    order,s,t=fuse([a,b,[]])
    assert len(order)==28 and s["x/r",1]==1/61 and s["x/r",20]==1/80
    assert ("x/r",21) not in s and t["y/r",1]=={1:1}
    assert fuse([b,b])[1]["y/r",1]==2/61
    assert len(fuse([a],full=True)[0])==21


def test_tie_and_missing():
    assert fuse([[2,1],[1,2]])[0]==[1,2]
    assert fuse([[3,1],[4,2]])[0]==[3,4,1,2]
    assert fuse([[],[]])[0]==[]
    assert fuse([[8],[2],[8]])[1][8]==2/61


class Fixed:
    model_revision = "r1"

    def __init__(self, name):
        self.model_id = name
        self.fail = False

    def encode(self, texts):
        if self.fail:
            raise RuntimeError("offline")
        return [[1., 0.] for _ in texts]


def test_indices_fallback_and_snapshot(tmp_path):
    path = tmp_path / "repo.db"
    with SQLiteRepository(path) as db:
        first = db.save_snapshot("a/b", [Issue(i, "sample title") for i in range(1, 9)])
        second = db.save_snapshot("a/b", [Issue(11, "later")])
    app = SQLiteSearchBackend(path, "minilm", "blend", rank_fusion=True)
    app._embedder = Fixed("mini")
    app._secondary = Fixed("other")
    def search(sid):
        return app.search(SearchRequest(repository="a/b", snapshot_id=sid, method="semantic", problem="테스트",top_k=5))
    found = search(first.snapshot_id)
    assert len(found.results)==5 and found.results[0].score==2/61
    assert found.results[0].score_kind=="rank_fusion"
    a,b=app._fusion_indices
    assert a is not b and a.key!=b.key
    assert search(first.snapshot_id)==found
    assert a is app._fusion_indices[0] and b is app._fusion_indices[1]
    app._secondary.fail=True
    item=search(first.snapshot_id)
    assert item.model["fallback"]=="e5_unavailable"
    assert item.results[0].score_kind=="passage_blend"
    app._secondary.fail=False
    assert search(second.snapshot_id).results[0].number==11
    assert app._fusion_indices[0].key!=a.key and app._fusion_indices[1].key!=b.key


def test_config_validation(tmp_path):
    with pytest.raises(ValueError):
        SQLiteSearchBackend(tmp_path / "x", "e5", "max", rank_fusion=True)

