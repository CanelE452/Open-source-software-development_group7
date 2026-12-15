from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.api.sqlite_search import SQLiteSearchBackend
from backend.app.collection.issues import collect_issues
from backend.app.integrations.github import GitHubError, GitHubUnavailable
from backend.app.main import create_app
from backend.app.schemas.search import SearchRequest
from backend.app.storage import Issue, SQLiteRepository
from backend.tests.conftest import comment, factory_for, issue, make_client, make_settings, pull_request


PATH = "https://api.github.com/repositories/123/issues"
NEXT = PATH + "?after=abc%2Bdef%3D&state=all&per_page=2"


def page(items, url=None):
    return httpx.Response(200, json=items, headers={"Link": f'<{url}>; rel="next"'} if url else {})


def collect(handler, **overrides):
    settings = make_settings(**overrides)
    with make_client(handler, settings) as client:
        return collect_issues(client, "o", "r", settings=settings)


def test_cursor_preserves_query_and_deduplicates_through_pr_and_empty_pages():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            assert request.url.params["state"] == "all"
            return page([issue(1), pull_request(4)], NEXT)
        if len(seen) == 2:
            assert seen[-1] == NEXT
            return page([], PATH + "?after=second")
        if len(seen) <= 7:
            return page([pull_request(8), pull_request(9)], PATH + "?after=" + str(len(seen)))
        return page([issue(1), issue(2, state="closed")])

    result = collect(handler, max_issues=2)
    assert [i.number for i in result.issues] == [1, 2]
    scope = result.metadata.scope
    assert scope.pages_fetched == scope.requests_made == len(seen) == 8
    assert (scope.raw_count, scope.duplicates, scope.pull_requests_excluded) == (14, 1, 11)
    assert not result.metadata.partial_collection


@pytest.mark.parametrize("bad", [
    "https://attacker.example/repos/o/r/issues?page=2",
    "https://api.github.com@attacker.example/repos/o/r/issues?page=2",
    "http://api.github.com/repos/o/r/issues?page=2",
    "https://api.github.com/repos/o/other/issues?page=2",
    "https://api.github.com/repos/o/r/issues/1/comments?page=2",
    "https://api.github.com/repos/o/r/../r/issues?page=2",
    "broken",
])
def test_malformed_next_never_sends_another_request(bad):
    calls = []

    def handler(request):
        calls.append(request.url)
        assert request.headers.get("authorization")
        return page([issue(1)], bad)

    result = collect(handler, github_token="test-only")
    assert len(calls) == 1
    assert result.metadata.partial_collection
    assert result.metadata.scope.stop_reason
    assert not result.metadata.scope.comment_count


@pytest.mark.parametrize("failure", ["loop", "timeout", "redirect", "rate", "invalid", "422"])
def test_later_failure_preserves_prefix(failure):
    def handler(request):
        if str(request.url) != NEXT:
            return page([issue(1)], NEXT)
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if failure == "loop":
            return page([issue(2)], NEXT)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://attacker.example"})
        if failure == "rate":
            return httpx.Response(429)
        if failure == "invalid":
            return httpx.Response(200, text="invalid")
        return httpx.Response(422)

    result = collect(handler)
    assert result.metadata.partial_collection
    assert result.metadata.scope.requests_made == 2
    assert result.metadata.scope.pages_fetched == (2 if failure == "loop" else 1)
    assert result.issues[0].number == 1
    if failure == "422":
        assert "422" in result.metadata.scope.stop_reason


def test_request_budget_empty_and_cancellation():
    result = collect(lambda _: page([issue(1)], NEXT), issue_pages=1)
    assert result.metadata.partial_collection
    assert "예산" in result.metadata.scope.stop_reason
    empty = collect(lambda _: page([]))
    assert not empty.metadata.partial_collection and not empty.issues
    assert empty.metadata.scope.pages_fetched == 1
    with pytest.raises(GitHubError):
        collect(lambda _: page([pull_request(2)], NEXT), issue_pages=1)
    with make_client(lambda _: page([issue(1)], NEXT)) as client:
        client.cancelled = lambda: bool(client.issue_requests)
        result = collect_issues(client, "o", "r", settings=client.settings)
        assert "취소" in result.metadata.scope.stop_reason
        assert len(result.issues) == client.issue_requests == 1
    with make_client(lambda _: pytest.fail("late request")) as client:
        client.deadline = 0
        with pytest.raises(GitHubUnavailable):
            collect_issues(client, "o", "r", settings=client.settings)


@pytest.mark.parametrize(("budget", "status", "count"), [(0, "none", 0), (1, "partial", 1), (2, "complete", 2)])
def test_comments_are_bounded_and_attached_to_the_saved_snapshot(tmp_path, budget, status, count):
    def handler(request):
        if request.url.path.endswith("/issues"):
            return page([issue(1, comments=2)])
        if "after" in request.url.params:
            return page([comment(10), comment(11)])
        return page([comment(10)], PATH + "/1/comments?after=abc")

    result = collect(handler, comment_pages=budget)
    scope = result.metadata.scope
    assert scope.comment_requests == budget
    assert scope.comment_status == status
    assert scope.comment_count == count
    assert result.metadata.partial_collection == (budget < 2)
    path = tmp_path / "snap.db"
    sid = SQLiteSearchBackend(path).index("o/r", result.issues, result.metadata)
    with SQLiteRepository(path) as db:
        assert [c.id for c in db.get_issue(sid, 1).comments] == [10, 11][:count]
    response = SQLiteSearchBackend(path).search(
        SearchRequest(repository="o/r", snapshot_id=sid, problem="comment", method="bm25")
    )
    assert response.embedding_state == "not_ready"
    if count:
        ev = response.results[0].evidence
        assert ev.source_type == "comment" and ev.comment_id == 10
        assert ev.url.endswith("/issues/1#issuecomment-10") and ev.excerpt == "comment 10"
    else:
        assert response.results == []


def test_api_pins_partial_snapshot_rejects_foreign_ids_and_preserves_empty(tmp_path):
    path = tmp_path / "snap.db"
    with SQLiteRepository(path) as db:
        old = db.save_snapshot("o/r", [Issue(1, "previous")])
        other = db.save_snapshot("o/other", [Issue(1, "other")])
        partial = db.save_snapshot("o/r", [Issue(1, "recent")], partial_collection=True)
        empty = db.save_snapshot("o/empty", [])
    app = create_app()
    app.state.search_backend = SQLiteSearchBackend(path)
    app.state.github_client_factory = factory_for(lambda _: httpx.Response(422))
    with TestClient(app) as c:
        payload = dict(repository="o/r", problem="previous", method="bm25")
        for sid in ["missing", other.snapshot_id]:
            res = c.post("/api/search", json={**payload, "snapshot_id": sid})
            assert res.status_code == 404 and res.json()["error"]["code"] == "snapshot_not_found"
        job = c.post("/api/repositories/analyze", json={"repository": "o/r"}).json()
        state = c.get("/api/repositories/jobs/" + job["job_id"]).json()
        assert state["state"] == "failed" and not state["progress"]["indexed"]
        assert c.post("/api/search", json=payload).json()["snapshot_id"] == partial.snapshot_id
        payload["snapshot_id"] = old.snapshot_id
        assert c.post("/api/search", json=payload).json()["results"][0]["title"] == "previous"
        res = c.post("/api/search", json={"repository": "o/empty", "problem": "한국어"}).json()
        assert res["snapshot_id"] == empty.snapshot_id and not res["results"]


def test_parallel_semantic_requests_prepare_only_one_index_and_expose_status(tmp_path):
    path = tmp_path / "snap.db"
    with SQLiteRepository(path) as db:
        sid = db.save_snapshot("o/r", [Issue(1, "English")]).snapshot_id
    started, resume = Event(), Event()
    texts = []

    class Encoder:
        model_id, model_revision = "test", "v1"

        def encode(self, batch):
            texts.extend(batch)
            if "English" in batch:
                started.set()
                assert resume.wait(5)
            return [[1, 2] for _ in batch]

    backend = SQLiteSearchBackend(path)
    backend._embedder = Encoder()
    req = SearchRequest(repository="o/r", problem="문제", method="semantic")
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(backend.search, req) for _ in range(2)]
        assert started.wait(5)
        assert backend.embedding_state(sid) == "preparing"
        resume.set()
        assert [j.result().embedding_state for j in jobs] == ["ready", "ready"]
        assert texts.count("English") == 1 and texts.count("문제") == 2


def test_job_cancellation_and_failed_counts_do_not_replace_saved_data(tmp_path):
    from backend.app.api.jobs import JobStore, run_analysis

    jobs = JobStore()
    backend = SQLiteSearchBackend(tmp_path / "cancel.db")
    job = jobs.create("o/r")

    def handler(_):
        assert jobs.cancel(job.job_id)
        return page([issue(2), pull_request(9)], NEXT)

    def run(active, respond):
        run_analysis(
            job_store=jobs, job_id=active.job_id, client_factory=factory_for(respond),
            search_backend=backend, settings=make_settings(),
        )
        return jobs.get(active.job_id)

    partial = run(job, handler)
    assert partial.state == "partial" and partial.progress.indexed
    assert partial.progress.issue_requests == 1 and partial.progress.pull_requests_excluded == 1
    assert not jobs.cancel(job.job_id)
    failed = run(jobs.create("o/r"), lambda _: httpx.Response(422))
    assert failed.state == "failed" and failed.progress.issue_requests == 1
    assert failed.progress.pages_fetched == 0 and not failed.progress.indexed
    result = backend.search(SearchRequest(repository="o/r", problem="issue", method="bm25"))
    assert result.snapshot_id == partial.collection.snapshot_id


def test_search_returns_only_requested_repository_context_and_model_error(tmp_path):
    path = tmp_path / "out.db"
    with SQLiteRepository(path) as db:
        snapshot = db.save_snapshot("o/r", [Issue(1, "title", "abc\n\nrelevant\n\nafter")])
    backend = SQLiteSearchBackend(path, "other")
    app = create_app()
    app.state.search_backend = backend
    with TestClient(app) as c:
        payload = {"repository": "o/r", "problem": "relevant"}
        assert c.post("/api/search", json=payload).status_code == 503
        assert backend.embedding_state(snapshot.snapshot_id) == "failed"
        res = c.post("/api/search", json={**payload, "method": "bm25"})
        assert res.status_code == 200 and res.json()["model"] is None
        assert res.json()["results"][0]["score_kind"] == "bm25"


def test_empty_and_malformed_links_are_not_followed():
    for link in ["invalid header", '<>; rel="next"', '<https://api.github.com/x>; rel="next"']:
        result = collect(lambda _: httpx.Response(200, json=[issue(1)], headers={"Link": link}))
        assert result.metadata.partial_collection
        assert result.metadata.scope.requests_made == 1


def test_raw_cap_with_pr_heavy_pages_is_partial():
    def handler(request):
        n = int(request.url.params.get("page", 1))
        return page([issue(3)] + [pull_request(i) for i in range(10, 109)], PATH + f"?page={n + 1}")

    result = collect(handler, max_issues=2000, per_page=100, issue_pages=120)
    assert result.metadata.scope.raw_count == 10000
    assert result.metadata.scope.issue_count == 1
    assert "원시" in result.metadata.scope.stop_reason


def test_wrong_issue_comment_is_never_indexed():
    def handler(request):
        if request.url.path.endswith("/issues"):
            return page([issue(2, comments=1)])
        return page([comment(4)])

    result = collect(handler)
    assert result.metadata.partial_collection and not result.issues[0].comments
    assert result.metadata.scope.comment_status == "none"
