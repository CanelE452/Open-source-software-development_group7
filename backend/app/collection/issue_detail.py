"""선택한 Issue 하나의 본문·댓글·원문 링크 수집.

요약 담당에게 넘길 입력을 만든다. 댓글을 끝까지 받지 못하면 부분 수집으로 표시한다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.app.core.config import Settings, get_settings
from backend.app.integrations.github import (
    GitHubClient,
    GitHubError,
    RepositoryNotFound,
)
from backend.app.schemas.collection import CollectedComment
from backend.app.schemas.issues import IssueDetailResponse


def _comment_from_raw(raw: dict[str, Any]) -> CollectedComment:
    user = raw.get("user") or {}
    return CollectedComment(
        id=raw.get("id"),
        html_url=raw.get("html_url"),
        body=raw.get("body"),
        author=user.get("login"),
        created_at=raw.get("created_at"),
    )


def collect_comments(
    client: GitHubClient, owner: str, repo: str, number: int, expected: int, settings: Settings
) -> tuple[list[CollectedComment], str | None]:
    if not expected:
        return [], None
    items: dict[int, CollectedComment] = {}
    if not settings.max_comments:
        return [], "댓글 수집 상한이 0입니다."
    try:
        for batch, more in client.pages(owner, repo, per_page=settings.per_page, number=number):
            for raw in batch:
                comment = _comment_from_raw(raw)
                cid = comment.id
                url = f"https://github.com/{owner}/{repo}/issues/{number}#issuecomment-{cid}"
                if not cid or cid < 1 or (comment.html_url or "").lower() != url.lower():
                    raise GitHubError("댓글 번호 또는 링크가 일치하지 않습니다.")
                if len(items) >= settings.max_comments and cid not in items:
                    return list(items.values()), "댓글 수집 상한에 도달했습니다."
                items[cid] = comment
            if more and len(items) >= settings.max_comments:
                return list(items.values()), "댓글 수집 상한에 도달했습니다."
    except GitHubError as exc:
        return list(items.values()), str(exc)
    except (ValueError, TypeError, AttributeError):
        return list(items.values()), "잘못된 댓글 응답입니다."
    reason = f"댓글 {expected}개 중 {len(items)}개만 수집했습니다." if len(items) < expected else None
    return list(items.values()), reason


def collect_issue_detail(
    client: GitHubClient,
    owner: str,
    repo: str,
    number: int,
    *,
    settings: Settings | None = None,
) -> IssueDetailResponse:
    """Issue 본문과 댓글을 수집한다. PR 번호가 들어오면 404로 처리한다."""

    settings = settings or get_settings()
    slug = f"{owner}/{repo}"

    raw = client.get_issue(owner, repo, number)
    if "pull_request" in raw:
        # 이 서비스는 Issue만 다룬다. PR 번호는 없는 Issue로 취급한다.
        raise RepositoryNotFound(f"#{number}은(는) Issue가 아니라 Pull Request입니다.")

    if (raw.get("html_url") or "").lower() != f"https://github.com/{slug}/issues/{number}".lower():
        raise GitHubError("Issue 원문 링크가 저장소 또는 번호와 일치하지 않습니다.")
    user = raw.get("user") or {}
    expected_comments = raw.get("comments", 0) or 0

    comments, reason = collect_comments(client, owner, repo, number, expected_comments, settings)

    return IssueDetailResponse(
        repository=slug,
        number=raw["number"],
        title=raw.get("title") or "",
        html_url=raw.get("html_url") or "",
        state=raw.get("state") or "open",
        body=raw.get("body"),
        author=user.get("login"),
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
        comments=comments,
        comment_count=len(comments),
        collected_at=datetime.now(timezone.utc).isoformat(),
        partial_collection=bool(reason),
        notes=[reason] if reason else [],
    )
