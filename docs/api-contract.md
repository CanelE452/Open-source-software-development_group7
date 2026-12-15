# API 계약

모든 경로에 `/api` 접두사가 붙는다. 경로나 필드를 바꾸면 이 문서와 `frontend/src/types/`도
함께 수정한다. 기본 앱은 SQLite 검색과 로컬 Ollama 요약을 각각 연결한다.

## 구현: 서버 상태

`GET /api/health` → HTTP 200

```json
{"status": "ok", "service": "issue-finder"}
```

프로세스가 HTTP 요청에 응답하는지만 확인한다. DB·GitHub·모델 준비 상태를 보장하지 않는다.

## 구현: 저장소 분석과 작업 상태

`POST /api/repositories/analyze` → HTTP 202. 공개 저장소의 열린 이슈와 닫힌 이슈를 최신 작성순으로 수집해 SQLite에 저장한다. 작업 ID로 진행 상황을 확인한다.

요청:

```json
{"repository": "owner/repo", "max_issues": 300}
```

`repository`는 `owner/repo` 또는 전체 URL. `max_issues`는 선택(1~2000). 형식이 잘못되면 400.

응답:

```json
{"job_id": "…", "repository": "owner/repo", "state": "queued"}
```

`GET /api/repositories/jobs/{job_id}` → HTTP 200. 없는 작업이면 404.

```json
{
  "job_id": "…",
  "repository": "owner/repo",
  "state": "completed",
  "progress": {"collected_issues": 42, "collected_comments": 2, "indexed": true,
               "embedding_state": "not_ready", "issue_requests": 1, "comment_requests": 1,
               "pages_fetched": 1, "raw_count": 50, "pull_requests_excluded": 8},
  "collection": {
    "repository": "owner/repo",
    "collected_at": "2026-10-29T00:00:00+00:00",
    "snapshot_id": "a1b2c3d4e5f60718",
    "scope": {
      "state": "all", "per_page": 100, "max_issues": 300,
      "pages_fetched": 1, "issue_count": 42, "pull_requests_excluded": 8,
      "raw_count": 50, "requests_made": 1, "duplicates": 0, "stop_reason": null,
      "comment_requests": 1, "comment_count": 2, "expected_comments": 2,
      "comment_status": "complete", "comment_stop_reason": null
    },
    "partial_collection": false,
    "notes": []
  },
  "error": null,
  "created_at": "…",
  "updated_at": "…"
}
```

`state`는 `queued | collecting | indexing | completed | partial | failed`. 부분 수집이면
`partial`이며 `collection.notes`에 사유를 남긴다. 실패하면 `failed`이며 `error`에 사유를 담는다.
`progress.indexed`는 SQLite 트랜잭션의 완료 여부다. 성공한 작업의 `collection.snapshot_id`를 검색에 사용한다. 실패 시 `collection`은 없을 수 있고 이전 스냅샷은 유지된다. 작업 상태는 프로세스를 재시작하면 사라진다.

- `scope.requests_made`는 실패를 포함한 이슈 목록 요청 수, `pages_fetched`는 정상 응답 페이지 수다. `raw_count`는 마지막 페이지 전체를 포함하며 `pull_requests_excluded`와 `duplicates`를 제외한 고유 이슈를 `max_issues`까지 저장한다.
- `comment_status`는 `none`(미수집), `partial`(일부), `complete`(댓글이 없는 경우 포함)다. 이전 형식은 `null`일 수 있다. `comment_count`는 실제 저장한 댓글 수다.
- `stop_reason`과 `comment_stop_reason`에 이슈와 댓글 중단 사유를 구분한다. 수량·호출·시간 제한, 잘못된 다음 링크나 후속 요청 오류로 범위를 확인하지 못했으면 부분 수집이다. 정상 마지막 페이지에서 저장할 이슈가 없으면 빈 스냅샷을 저장한다.
- `POST /api/repositories/jobs/{job_id}/cancel`은 대기·수집 중인 작업에 취소를 요청한다(202, 불가능하면 409). 다음 요청 전에 멈춘다. 확보한 이슈가 있으면 별도 부분본을 저장한다.
- `progress.embedding_state` 및 검색 응답의 `embedding_state`는 `not_ready | preparing | ready | failed`다. 첫 의미·혼합 검색에서 모델을 로드하고 구간 벡터를 준비한다. 재시작하면 디스크 캐시를 확인할 때까지 미준비로 표시한다.

## 구현: 검색

`POST /api/search` → HTTP 200. 모델을 준비하거나 실행할 수 없으면 503(`search_unavailable`).

```json
{
  "repository": "owner/repository",
  "snapshot_id": "a1b2c3d4e5f60718",
  "problem": "관찰한 문제 상황",
  "error": "선택적 오류 메시지",
  "environment": "선택적 버전·환경",
  "method": "hybrid",
  "top_k": 5
}
```

`problem`은 필수, `method`는 `bm25 | semantic | hybrid`, `top_k`는 1~20 사이의 정수이며 기본값은 5다. 문자열, 실수, 불리언은 422로 거부한다. 응답에는 Issue
번호·제목·원문 URL·점수와 점수 종류를 넣고, 검색한 스냅샷 정보를 함께 제공한다. 검색 점수는
중복 확률이나 해결 성공률로 표현하지 않는다.

- 서버는 방식 생략 시 `hybrid`, 화면은 기본 `semantic`을 사용한다. `error`, `environment`, `snapshot_id`는 선택 사항이다. 시점 생략 시 해당 저장소의 가장 최근 수집본(부분본 포함)을 사용한다. 지정한 시점이 없거나 저장소가 다르면 404다.
- `score_type`은 요청 방식이다. 단어 검색의 `score_kind`는 `bm25`, 혼합 검색은 `rrf`다. 의미 검색은 기본값 `ISSUE_FINDER_PASSAGE_SCORE=max`에서 `cosine`을 반환한다. MiniLM에서 `ISSUE_FINDER_PASSAGE_SCORE=blend`를 지정하면 `passage_blend`(구간 종합 점수)를 반환한다. 각 질의 창에서 서로 다른 원문 위치의 최고점에 75%, 차점에 25%를 부여한다. 구간이 하나면 그 점수를 사용하고 긴 질문은 창별 점수를 평균한다. 혼합 검색도 같은 의미 순위를 사용한다. `model`은 의미·혼합 검색에 사용한 `model_id`와 `model_revision`을 담는다.
- `evidence`는 실제 선택한 제목(`title`), 본문(`issue_body`), 댓글(`comment`)의 `excerpt`와 원문 URL을 담는다. `start`부터 `end` 직전까지의 원문 유니코드 코드 포인트 범위다. 짧은 발췌의 `before`·`after`는 읽기용 주변 문장이다. 댓글은 `comment_id`와 해당 댓글 링크를 함께 반환한다. 표시할 발췌가 없으면 `evidence`는 `null`이고 이슈 링크는 `html_url`에서 확인한다. 이슈 점수는 발췌 선택과 별도로 계산한다.
- 스냅샷이 없으면 200, `results: []`, `snapshot_id`·`collected_at`·`scope`가 모두 `null`이다. 범위가 없는 CLI 자료는 `scope`만 `null`일 수 있다. 일치하는 문서가 없어도 시점과 부분 수집 표시를 유지한다.

다음은 형식 예시다.

```json
{
  "repository": "owner/repository",
  "method": "hybrid",
  "embedding_state": "ready",
  "model": {"model_id": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            "model_revision": "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"},
  "results": [
    {"number": 7, "title": "App freezes", "html_url": "https://github.com/owner/repository/issues/7",
     "score": 0.0328, "score_type": "hybrid", "score_kind": "rrf", "state": "closed",
     "evidence": {"source_type": "title", "comment_id": null, "excerpt": "App freezes",
                  "start": 0, "end": 11, "url": "https://github.com/owner/repository/issues/7",
                  "before": "", "after": ""}}
  ],
  "snapshot_id": "a1b2c3d4e5f60718",
  "collected_at": "2026-10-29T00:00:00+00:00",
  "partial_collection": false,
  "scope": {"state": "all", "per_page": 100, "max_issues": 300,
            "pages_fetched": 1, "issue_count": 42, "pull_requests_excluded": 8,
      "raw_count": 50, "requests_made": 1, "duplicates": 0, "stop_reason": null,
      "comment_requests": 1, "comment_count": 2, "expected_comments": 2,
      "comment_status": "complete", "comment_stop_reason": null}
}
```

## 구현: Issue 상세

`GET /api/repositories/{owner}/{repo}/issues/{number}` → HTTP 200. 선택한 Issue의 본문·댓글·
원문 링크를 GitHub에서 새로 조회한다. 검색 시점의 댓글에는 영향을 주지 않는다. PR 번호나 없는 Issue는 404.

```json
{
  "repository": "owner/repo",
  "number": 47752,
  "title": "…",
  "html_url": "https://github.com/…",
  "state": "closed",
  "body": "…",
  "author": "alice",
  "created_at": "…",
  "updated_at": "…",
  "comments": [
    {"id": 1, "html_url": "https://github.com/…#issuecomment-1",
     "body": "…", "author": "bob", "created_at": "…"}
  ],
  "comment_count": 1,
  "collected_at": "2026-10-29T00:00:00+00:00",
  "partial_collection": false,
  "notes": []
}
```

## 구현: 요약

`POST /api/repositories/{owner}/{repo}/issues/{number}/summary` → HTTP 200. 원문을 수집한 뒤
로컬 Ollama에 요약을 요청한다. 연결 오류·시간 초과·형식 오류는 `status: failed`, 근거가 없으면 `insufficient_evidence`다.

요약은 `problem`, `conditions`, `solution`, `discussion`, `follow_up`, `unknowns` 항목을
사용한다. 각 항목에는 `text`와 `evidence`가 있다. 근거는 원문 `url`과 짧은 `excerpt`를 함께
보관하고, `source_type`으로 본문(`issue_body`)·댓글(`comment`)을 구분한다. 설명할 근거가
없으면 만들어 채우지 않는다.

```json
{
  "repository": "owner/repo",
  "number": 47752,
  "html_url": "https://github.com/…",
  "problem": {"text": null, "evidence": []},
  "conditions": {"text": null, "evidence": []},
  "solution": {"text": null, "evidence": []},
  "discussion": {"text": null, "evidence": []},
  "follow_up": {"text": null, "evidence": []},
  "unknowns": {"text": null, "evidence": []},
  "status": "insufficient_evidence",
  "partial_collection": false
}
```

`status`는 `completed | insufficient_evidence | failed`를 구분한다. 요약 실패 시에도 원문과
확보한 근거를 계속 확인할 수 있어야 한다. 이 형식은 요약 담당의 `IssueSummary`와 같다.

## 공통 오류 응답

요청 본문 검증 실패는 FastAPI 기본 422를 사용한다. 그 밖의 도메인 오류는 아래 형식이다.

```json
{"error": {"code": "invalid_repository", "message": "…", "detail": null}}
```

| code | HTTP | 상황 |
| --- | --- | --- |
| `invalid_repository` | 400 | 저장소 형식 오류 |
| `not_found` | 404 | 저장소·Issue 없음 또는 PR 번호 |
| `rate_limited` | 429 | GitHub 호출 제한(`detail.retry_after` 초) |
| `upstream_unavailable` | 502 | GitHub 네트워크·서버 오류 |
| `search_unavailable` | 503 | 검색 모델 준비·실행 실패 |
| `summary_unavailable` | 503 | 요약 모듈 미연결 |

`snapshot_not_found`는 404, 그 밖의 GitHub 요청 실패(`github_error`)는 502, SQLite 조회 실패(`internal_error`)는 500이다. 수집 작업 중 발생한 오류는 작업 상태의 `error`에서 확인한다.

## 모듈 연결점

`api/dependencies.py`에서 `SQLiteSearchBackend`와 `OllamaSummaryBackend`를 주입한다. `app.state`에 이미 등록한 테스트용 객체를 유지한다.

## 로컬 순위 결합 검색

ISSUE_FINDER_RANK_FUSION=1은 minilm, blend 설정에서 의미 검색에만 적용한다. MiniLM 구간 종합 순위와 E5 최고점 순위에서 각각 20개를 합친다. 동점은 가장 높은 단일 순위와 이슈 번호로 해결한다. 근거는 순위가 높은 경로부터 선택한다. 각 경로는 1/(60+순위)를 기여한다. score_type은 semantic, score_kind는 rank_fusion이며 model에 secondary_model_id, secondary_model_revision, fusion을 추가한다. E5 실패 시 fallback이 e5_unavailable이고 MiniLM 구간 종합으로 복귀한다. hybrid는 기존 BM25와 MiniLM 구간 종합을 사용한다.

## 한국어 증상 검색 C6

서버를 시작하기 전에 ISSUE_FINDER_C6_MODELS를 로컬 모델 폴더의 절대 경로로 설정하면 의미 검색에서 C6를 사용한다. 값이 없으면 기존 검색 설정을 유지한다. C6 설정이 있으면 MiniLM 구간 종합 및 E5 결합을 사용하며 혼합 검색은 BM25와 MiniLM 구간 종합을 쓴다. 단어 검색은 기존과 같다.

POST /api/search에서 method를 semantic으로 지정한다. 자동 번역은 문제 설명에만 적용한다. 각 언어와 모델별로 50개까지 이슈를 모은 후 한국어와 원문으로 재채점한다. top_k는 최종 반환 개수다. score_kind는 rerank이며 점수는 음수 또는 1을 넘을 수 있다. 확률로 해석하지 않는다. model.strategy는 C6, scorer는 bge, candidates와 rescored는 후보 수와 재채점 수, translations는 번역 횟수다. model 값들은 문자열이다.

추가 모델이 실패하면 model.strategy가 B2, score_kind가 rank_fusion으로 바뀌며 model.fallback에 예외 종류를 기록한다. 이 경로에서 기본 모델도 실패하면 검색 오류를 반환한다. 기존 요청·응답 구조 및 원문 위치는 유지한다.

[실행과 모델 배치 안내](c6-search.md)
