# Core

공동 담당: 백엔드 담당자.

환경변수와 로깅 등 백엔드 공통 설정을 둔다. `config.py`의 `get_settings()`가 저장소 루트의 `.env`와 환경변수를 읽는다. 이미 설정된 환경변수는 `.env`보다 우선한다.

| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `GITHUB_TOKEN` | 없음 | GitHub API 토큰. 없어도 공개 저장소를 수집할 수 있다 |
| `GITHUB_API_BASE` | `https://api.github.com` | GitHub API 주소 |
| `GITHUB_API_VERSION` | `2022-11-28` | GitHub API 버전 헤더 |
| `GITHUB_USER_AGENT` | `issue-finder` | 요청 User-Agent |
| `GITHUB_TIMEOUT` | `30` | 요청 제한 시간(초) |
| `GITHUB_PER_PAGE` | `100` | 페이지당 수집 개수(최대 100) |
| `COLLECTION_MAX_ISSUES` | `300` | Issue 수집 상한 |
| `COLLECTION_MAX_COMMENTS` | `300` | Issue당 댓글 수집 상한 |

`GITHUB_API_BASE`는 공개 GitHub REST API 주소만 허용한다. `COLLECTION_ISSUE_PAGES`는 목록 요청 예산(50), `COLLECTION_COMMENT_PAGES`는 작업 전체의 댓글 요청 예산(12)이다. `COLLECTION_TIMEOUT`은 작업의 다음 요청을 허용할 시간(기본 180초)이다. 원시 목록은 최대 10,000건까지 확인한다.

`ISSUE_FINDER_DB_PATH`는 SQLite 파일 경로, `ISSUE_FINDER_EMBEDDING_MODEL`은 검색 모델(`minilm` 또는 `e5`)이다. 로컬 요약은 `OLLAMA_BASE_URL`과 `OLLAMA_MODEL`을 사용한다. [.env.example](../../../.env.example)을 참고한다.
