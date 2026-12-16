"""저장소 Issue 목록 수집.

GitHub Issue 목록에는 Pull Request가 섞여 오므로 PR을 제외한다. 수집 범위와 시각,
부분 수집 여부를 메타데이터로 남긴다. 네트워크 실패나 호출 제한이 이미 받은 데이터를
버리지 않도록, 일부라도 받았으면 부분 수집으로 표시하고 멈춘다.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.app.collection.issue_detail import collect_comments
from backend.app.core.config import Settings, get_settings
from backend.app.integrations.github import (
    GitHubClient,
    GitHubError,
)
from backend.app.schemas.collection import (
    CollectedIssue,
    CollectionMetadata,
    CollectionScope,
)


@dataclass
class CollectionResult:
    issues: list[CollectedIssue]
    metadata: CollectionMetadata


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_snapshot_id(slug: str, collected_at: str, numbers: list[int]) -> str:
    """저장소·시각·Issue 번호로 재현 가능한 짧은 스냅샷 식별자를 만든다."""

    joined = ",".join(str(n) for n in numbers)
    digest = hashlib.sha256(f"{slug}|{collected_at}|{joined}".encode()).hexdigest()
    return digest[:16]


def _issue_from_raw(raw: dict[str, Any]) -> CollectedIssue:
    user = raw.get("user") or {}
    labels = [
        label.get("name", "")
        for label in raw.get("labels", [])
        if isinstance(label, dict)
    ]
    return CollectedIssue(
        number=raw["number"],
        title=raw.get("title") or "",
        html_url=raw.get("html_url") or "",
        state=raw.get("state") or "open",
        body=raw.get("body"),
        author=user.get("login"),
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
        comment_count=raw.get("comments", 0) or 0,
        labels=[name for name in labels if name],
    )


def collect_issues(
    client: GitHubClient,
    owner: str,
    repo: str,
    *,
    settings: Settings | None = None,
    max_issues: int | None = None,
) -> CollectionResult:
    """PR을 제외한 Issue를 수집하고 메타데이터와 함께 돌려준다."""

    settings = settings or get_settings()
    limit = max_issues or settings.max_issues
    per_page = settings.per_page
    slug = f"{owner}/{repo}"

    issues: list[CollectedIssue] = []
    scope = CollectionScope(per_page=per_page, max_issues=limit)
    seen = set()
    try:
        for batch, more in client.pages(owner, repo, per_page=per_page):
            for raw in batch:
                if "pull_request" in raw:
                    continue
                try:
                    item = _issue_from_raw(raw)
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise GitHubError("Issue 응답 형식이 잘못되었습니다.") from exc
                expected = f"https://github.com/{slug}/issues/{item.number}"
                if (item.number < 1 or not item.title.strip() or item.state not in {"open", "closed"}
                        or item.html_url.lower() != expected.lower() or item.comment_count < 0):
                    raise GitHubError("Issue 번호, 내용 또는 저장소가 일치하지 않습니다.")
                if item.number in seen:
                    scope.duplicates += 1
                    continue
                seen.add(item.number)
                if len(issues) == limit:
                    scope.stop_reason = "이슈 수집 상한에 도달했습니다."
                    continue
                issues.append(item)
            if more and len(issues) == limit:
                scope.stop_reason = "이슈 수집 상한에 도달했습니다."
            elif more and client.raw_count >= 10000:
                scope.stop_reason = "원시 항목 수집 상한에 도달했습니다."
            if scope.stop_reason:
                break
    except GitHubError as exc:
        if not issues:
            raise
        scope.stop_reason = str(exc)

    if scope.stop_reason and not issues:
        raise GitHubError(scope.stop_reason)
    scope.pages_fetched = client.pages_fetched
    scope.raw_count = client.raw_count
    scope.pull_requests_excluded = client.pr_count
    scope.requests_made = client.issue_requests
    scope.issue_count = len(issues)
    scope.expected_comments = sum(i.comment_count for i in issues)
    short_issues = 0
    for item in issues:
        if not item.comment_count:
            continue
        item.comments, reason = collect_comments(
            client, owner, repo, item.number, item.comment_count, settings
        )
        scope.comment_count += len(item.comments)
        if not reason:
            continue
        if client.halted:
            # 예산·시간·호출 제한·취소: 다음 이슈도 실패하므로 여기서 멈춘다.
            scope.comment_stop_reason = reason
            break
        # 이 이슈만 댓글이 덜 모였다(삭제·숨김 등). 다음 이슈는 계속 모은다.
        short_issues += 1
    if short_issues and not scope.comment_stop_reason:
        scope.comment_stop_reason = f"댓글이 일부 빠진 이슈가 {short_issues}개 있습니다."
    scope.comment_requests = client.comment_requests
    scope.comment_status = "complete"
    if scope.comment_stop_reason:
        scope.comment_status = "partial" if scope.comment_count else "none"
    notes = [r for r in (scope.stop_reason, scope.comment_stop_reason) if r]
    collected_at = utc_now_iso()
    numbers = [issue.number for issue in issues]
    metadata = CollectionMetadata(
        repository=slug,
        collected_at=collected_at,
        snapshot_id=make_snapshot_id(slug, collected_at, numbers),
        scope=scope,
        partial_collection=bool(notes),
        notes=notes,
    )
    return CollectionResult(issues=issues, metadata=metadata)
