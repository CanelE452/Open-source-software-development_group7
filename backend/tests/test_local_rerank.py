import pytest
from types import SimpleNamespace
from backend.app.api.sqlite_search import SQLiteSearchBackend
from backend.app.api.backends import BackendUnavailable, SnapshotNotFound
from backend.app.schemas.search import SearchRequest
from backend.app.search.advanced import fuse, document, retrieve, LocalModels
from backend.app.search.engine import SearchEngine
from backend.app.search.passages import Evidence
from backend.app.storage import Issue, SQLiteRepository


def test_rrf():
    a = [(n,0) for n in [1,1,*range(2,22)]]
    b = [(n,0) for n in [*range(22,41),20]]
    votes, scores, order = fuse({'M':a,'E':b},20,60)
    assert 21 not in votes and scores[20] == 2/80 > scores[1] == 1/61
    assert order[:3] == [20,1,22]
    assert fuse({'M':a,'E':b},20,5)[2][0] == 1


def test_document():
    raw = '원문'*700
    d = Issue(2,'a'*400,body=raw)
    def body(start):
        return {2:Evidence('issue_body',None,d.url,start,start+600,raw[start:start+600])}
    doc,ev = document(d,[body(0),body(1)])
    assert len(doc['sources']) == 1 and ev.excerpt == raw[:600]
    assert doc['title_cut']==220 and len(doc['text'].encode()) <= 1380
    assert document(d,[{},{}])[1] is None


class Encoder:
    model_id='fixture'
    model_revision='1'
    def encode(self,texts):
        return [[1,0] for t in texts]


class Models:
    pool='KE50'
    kind='bge'
    batch=12
    def load(self):
        pass
    def translate(self,text):
        return text
    def score(self,query,docs):
        return {n:-float(n) for n in reversed(docs)},20


@pytest.fixture
def example(tmp_path):
    path=tmp_path/'test.sqlite3'
    with SQLiteRepository(path) as db:
        a=db.save_snapshot('a/b',[Issue(i,'### Title') for i in range(1,9)])
        b=db.save_snapshot('c/d',[Issue(1,'other title')])
    app=SQLiteSearchBackend(path,'minilm','blend',rank_fusion=True)
    app.strict_b2=True
    app.advanced=('test',Models())
    app._embedder=Encoder()
    app._secondary=Encoder()
    def query(s=a,repo=None):
        return app.search(SearchRequest(repository=repo or s.repository,snapshot_id=s.snapshot_id,
                                        problem='같은 입력',method='semantic',top_k=5))
    return app,query,a,b,path


def test_scope_and_index(example):
    app,query,a,b,path=example
    found=query()
    assert [h.score for h in found.results]==[-1,-2,-3,-4,-5]
    assert found.model['rescored']=='8' and found.results[0].evidence is None
    one=next(iter(app._snapshot_indices.values()))[0]
    assert query(b).results[0].title=='other title'
    assert query()==found and one is next(iter(app._snapshot_indices.values()))[0]
    with pytest.raises(SnapshotNotFound):
        query(a,b.repository)
    app._embedder.model_revision='other'
    query()
    assert next(iter(app._snapshot_indices.values()))[0] is not one


def test_identical_translation(example):
    app,query,a,b,path=example
    with SQLiteRepository(path) as db:
        pair=(SearchEngine(db,Encoder(),blend=True),SearchEngine(db,Encoder()))
        _,trace=retrieve(pair,Models(),a,db.list_issues(a.snapshot_id),'문제','ERR','v3',5,'trial')
        assert set(trace['paths'])=={'M','E'}
        assert 'ERR\nv3' in trace['windows']['M'][0]


@pytest.mark.parametrize('exc',[TimeoutError,FileNotFoundError,RuntimeError])
def test_failed_model(example,exc):
    app,query,a,b,path=example
    def unavailable():
        raise exc()
    app.advanced[1].load=unavailable
    reply=query()
    assert reply.model['strategy']=='B2' and reply.model['fallback']==exc.__name__
    assert reply.results[0].score_kind=='rank_fusion'
    app._secondary.encode=lambda _:unavailable()
    with pytest.raises(BackendUnavailable):
        query()


def test_actual_batch_mapping(monkeypatch,tmp_path):
    torch = pytest.importorskip("torch")
    class Data(dict):
        def to(self,device):
            return self
    class Tokenizer:
        def __call__(self,q,t,**kw):
            return dict(input_ids=[[int(v)]*int(v) for v in t])
        def pad(self,batch,**kw):
            return Data(x=torch.tensor([x[0] for x in batch['input_ids']]))
    m=LocalModels(tmp_path,'K50','bge')
    m.batch=2
    m.loaded['bge']=Tokenizer(),lambda x:SimpleNamespace(logits=x)
    docs={n:{'text':str(k)} for n,k in zip([8,4,3,9,2],[3,4,5,1,2])}
    assert m.score('ko',docs)[0]=={8:3,4:4,3:5,9:1,2:2}



def test_c6_opt_in(tmp_path, monkeypatch):
    from backend.app.core.config import get_settings
    from backend.app.main import create_app

    try:
        monkeypatch.setenv("ISSUE_FINDER_C6_MODELS", str(tmp_path))
        get_settings.cache_clear()
        backend = create_app().state.search_backend
        assert backend.advanced[0] == "C6"
        assert backend.advanced[1].kind == "bge"
        assert backend.advanced[1].pool == "KE50"
        assert backend.strict_b2 and backend._blend
        assert backend._embedder.local_files_only and backend._secondary.local_files_only
        monkeypatch.setenv("ISSUE_FINDER_C6_MODELS", "")
        get_settings.cache_clear()
        assert create_app().state.search_backend.advanced is None
    finally:
        get_settings.cache_clear()
