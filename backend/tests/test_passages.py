import pytest

from backend.app.search import SearchEngine
from backend.app.search import engine
from backend.app.search.embeddings import E5_MODEL_ID, E5_MODEL_REVISION
from backend.app.storage import Comment, Issue, SQLiteRepository


class Encoder:
    model_id, model_revision = "test/topics", "r1"

    def __init__(self):
        self.batches = []

    def encode(self, texts):
        self.batches.append(texts)
        return [[1, 0] if "멈춰" in text or "freeze" in text else [0, 1] for text in texts]


def test_korean_symptom_matches_only_english_tail_and_specific_comment(tmp_path):
    url = "https://github.com/o/r/issues/2"
    raw = "### log\n\n" + chr(96) * 3 + "\n" + "line " * 350 + "freeze on exit\n" + chr(96) * 3
    c = Comment(9, "first\n\nfreeze during upload", url + "#issuecomment-9")
    with SQLiteRepository(tmp_path / "local.db") as db:
        db.save_snapshot("o/r", [
            Issue(1, "Title only"), Issue(2, "Button", "Nothing here", url, comments=(c,)),
            Issue(3, "Logs", raw + "\n\nfreeze again", url[:-1] + "3"),
        ])
        encoder = Encoder()
        search = SearchEngine(db, encoder)
        assert not search.search("o/r", "멈춰").results
        hits = search.search("o/r", "멈춰", method="semantic", environment="env " * 300).results
        assert [h.number for h in hits] == [2, 3, 1]
        assert hits[0].evidence.comment_id == 9 and hits[0].evidence.url == c.url
        assert hits[0].evidence.excerpt == c.body[hits[0].evidence.start:hits[0].evidence.end]
        ev = hits[1].evidence
        assert ev.source_type == "issue_body" and ev.excerpt == raw[ev.start:ev.end]
        assert ev.start > 0 and "freeze on exit" in ev.excerpt
        assert hits[2].evidence.source_type == "title"
        assert all(len(t.split()) <= 126 for batch in encoder.batches for t in batch)
        hits = search.search("o/r", "설명 " * 200 + "멈춰", method="hybrid", top_k=2).results
        assert [h.number for h in hits] == [2, 3]


def test_e5_prefixes_revision_role_split_and_source_mapping(tmp_path, monkeypatch):
    encoder = Encoder()
    encoder.model_id, encoder.model_revision = E5_MODEL_ID, E5_MODEL_REVISION
    path = tmp_path / "cache.db"
    with SQLiteRepository(path) as db:
        db.save_snapshot("o/r", [Issue(4, "freeze")])
        SearchEngine(db, encoder).search("o/r", "멈춰", method="semantic")
        assert encoder.batches == [["query: 멈춰"], ["passage: freeze"]]
    with SQLiteRepository(path) as db:
        db.save_snapshot("x/z", [Issue(5, "freeze", url="https://github.com/x/z/issues/5")])
        search = SearchEngine(db, encoder)
        encoder.batches.clear()
        hit = search.search("x/z", "또 멈춰", method="semantic").results[0]
        assert encoder.batches == [["query: 또 멈춰"]]
        assert hit.number == 5 and hit.evidence.url.endswith("/x/z/issues/5")
        for field, value in [("model_revision", "b" * 40), ("model_id", "different")]:
            setattr(encoder, field, value)
            encoder.batches.clear()
            search.search("x/z", "멈춰", method="semantic")
            assert len(encoder.batches) == 2
        monkeypatch.setattr(engine, "TEXT_VERSION", "new-rule")
        encoder.batches.clear()
        search.search("x/z", "멈춰", method="semantic")
        assert encoder.batches == [["멈춰"], ["freeze"]]


@pytest.mark.parametrize("invalid", [[0, 0], [1, 2, 3], [float("inf"), 0]])
def test_bad_chunk_does_not_publish_half_index(tmp_path, invalid):
    with SQLiteRepository(tmp_path / "cache.db") as db:
        db.save_snapshot("o/r", [Issue(1, "okay", "bad")])
        encoder = Encoder()
        encoder.encode = lambda texts: [invalid if "bad" in x else [1, 0] for x in texts]
        with pytest.raises(ValueError, match="Embedding"):
            SearchEngine(db, encoder).search("o/r", "query", method="semantic")
        good = Encoder()
        SearchEngine(db, good).search("o/r", "query", method="semantic")
        assert good.batches == [["query"], ["okay", "okay\nbad"]]


def test_excerpt_is_distinct_from_context_and_long_metadata_does_not_displace_symptom(tmp_path):
    with SQLiteRepository(tmp_path / "context.db") as db:
        body = "first paragraph\n\nfreeze on upload\n\nlast paragraph"
        db.save_snapshot("o/r", [Issue(1, "UI", body)])
        encoder = Encoder()
        response = SearchEngine(db, encoder).search(
            "o/r", "멈춰", error="error " * 500, environment="device " * 500, method="semantic"
        )
        query = encoder.batches[0][0]
        assert query.startswith("멈춰\nerror") and len(query.split()) <= 126
        ev = response.results[0].evidence
        assert ev.excerpt == "freeze on upload"
        assert ev.before + ev.excerpt + ev.after == body
        assert ev.excerpt == body[ev.start:ev.end]


@pytest.mark.parametrize("method", ["semantic", "hybrid"])
@pytest.mark.parametrize("noise", [
    "Hi!", "Hello everyone,", "@owner @helper", "@user (audio), @other (model code)",
    "Output:", "Minimal reproducer:", "### System Info\n\n- Python version: 3.12\n- Platform: Linux",
    "### Who can help?", "### Reproduction", "### System Info", "_No response_",
    "<!-- Keep on adding more -->", "...", "sda", "- [ ] Model available",
    "### Expected behavior\n\nMemory stays constant", "## 기대 동작\n오류 없이 완료된다",
])
def test_noisy_peak_keeps_rank_but_quotes_actual_comment(tmp_path, method, noise):
    url = "https://github.com/o/r/issues/2"
    comment = Comment(7, "### Actual behavior\r\n\r\n한글 입력 중 멈춤", url + "#issuecomment-7")
    encoder = Encoder()

    def encode(texts):
        return [[1, 0] if t == "멈춰" or t.startswith("Editor input bug\n")
                else [4, 3] if "한글 입력 중 멈춤" in t else [0, 1] for t in texts]

    encoder.encode = encode
    with SQLiteRepository(tmp_path / "db") as db:
        db.save_snapshot("o/r", [
            Issue(1, "Unrelated issue"),
            Issue(2, "Editor input bug", noise, url, comments=(comment,)),
        ])
        hit, other = SearchEngine(db, encoder).search("o/r", "멈춰", method=method).results
        assert [hit.number, other.number] == [2, 1]
        assert hit.score == (1.0 if method == "semantic" else 1 / 61)
        ev = hit.evidence
        assert ev.comment_id == 7 and ev.url == comment.url
        assert ev.excerpt == comment.body[ev.start:ev.end] == "한글 입력 중 멈춤"


def test_expected_section_ends_at_actual_heading_and_keeps_short_error(tmp_path):
    body = "### Expected behavior\n\nNo freeze on exit\n\n### Actual behavior\n\nOOM"
    with SQLiteRepository(tmp_path / "db") as db:
        db.save_snapshot("o/r", [Issue(1, "freeze", body)])
        engine = SearchEngine(db, Encoder())
        assert engine.search("o/r", "freeze").results[0].evidence.excerpt == "freeze"
        assert engine.search("o/r", "OOM").results[0].evidence.excerpt == "OOM"


def test_bm25_skips_template_and_preserves_matching_span(tmp_path):
    body = "### System Info\n\n### Actual behavior\n\nSystem crashes on startup."
    with SQLiteRepository(tmp_path / "db") as db:
        db.save_snapshot("o/r", [Issue(1, "Failure during boot", body)])
        hit, = SearchEngine(db).search("o/r", "system").results
        assert hit.evidence.excerpt == "System crashes on startup."
        assert body[hit.evidence.start:hit.evidence.end] == hit.evidence.excerpt


@pytest.mark.parametrize("method", ["semantic", "hybrid"])
def test_no_quote_when_only_placeholders_remain(tmp_path, method):
    with SQLiteRepository(tmp_path / "db") as db:
        db.save_snapshot("o/r", [Issue(1, "...", "### Who can help?\n\n@helper\n\n</details>")])
        hit, = SearchEngine(db, Encoder()).search("o/r", "문제", method=method).results
        assert hit.number == 1 and hit.evidence is None
