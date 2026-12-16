# Collection

기본 담당: 신은지 (`@eunji8319`).

GitHub Issue와 댓글을 수집한다. 페이지네이션, API 호출 제한, 수집 범위, 부분 수집 표시를 함께 처리한다. GitHub 클라이언트는 `integrations/github.py`에 둔다.

| 파일 | 역할 |
|---|---|
| `repository.py` | `owner/repo` 또는 URL 검증 (`parse_repository`) |
| `issues.py` | 저장소 Issue 목록 수집, PR 제외, 수집 범위·스냅샷 식별자 기록 (`collect_issues`) |
| `issue_detail.py` | 선택한 Issue의 본문·댓글 수집 (`collect_issue_detail`) |

`GitHubClient.pages`는 응답의 다음 페이지 링크를 따라간다. 분석 작업은 이슈와 댓글을 `SQLiteSearchBackend.index`에서 한 번에 저장한다. 저장 완료 후 응답하는 `snapshot_id`는 SQLite의 식별자다. 제한·누락 사유는 `collection.notes`와 수집 범위를 확인한다.

댓글은 이슈 순서대로 모은다. 한 이슈의 댓글이 덜 모이면(삭제·숨김 등) 그 이슈만 부분 수집으로 기록하고 다음 이슈로 넘어간다. 댓글 요청 예산(`COLLECTION_COMMENT_PAGES`), 수집 시간(`COLLECTION_TIMEOUT`), GitHub 호출 제한, 취소 중 하나에 걸리면 그 자리에서 멈춘다. 이슈 목록 예산(`COLLECTION_ISSUE_PAGES`)이 바닥나도 이미 받은 이슈의 댓글은 계속 모은다. 댓글을 더 모으려면 `GITHUB_TOKEN`을 설정하고 댓글 요청 예산과 수집 시간을 늘린다.
