# API

기본 담당: 신은지 (`@eunji8319`).

HTTP 요청 검증, 응답, 오류 처리를 담당한다. 엔드포인트는 `routes/`에 나누고 `app/main.py`에서 라우터를 연결한다. 수집·검색·요약 처리는 해당 모듈에 둔다.

## 라우터

- `routes/health.py`: `GET /api/health`
- `routes/repositories.py`: 저장소 분석(`POST /api/repositories/analyze`), 작업 상태, Issue 상세, 요약
- `routes/search.py`: `POST /api/search`

## 모듈 연결

`dependencies.py`에서 `SQLiteSearchBackend`와 `OllamaSummaryBackend`를 등록한다. 작업 상태는 `jobs.py`의 메모리에 두며, 저장한 스냅샷은 서버 재시작 후에도 검색할 수 있다. 도메인 오류는 `errors.py`에서 변환한다.

API를 변경할 때는 [`docs/api-contract.md`](../../../docs/api-contract.md)와 프런트엔드 타입을 함께 수정한다.
