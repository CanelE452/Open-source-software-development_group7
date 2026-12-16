"""GitHub REST API 클라이언트.

수집 로직(`collection/`)이 사용한다. 여기서는 HTTP 요청·페이지네이션·오류 변환만
담당하고, PR 제외나 수집 범위 판단 같은 정책은 `collection/`에 둔다. 토큰은 서버
환경변수(`core.config`)로만 전달한다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from time import monotonic
from urllib.parse import urlsplit
from typing import Any

import httpx

from backend.app.core.config import Settings, get_settings


class GitHubError(Exception):
    """GitHub 연동에서 발생하는 오류의 기반 클래스."""


class RepositoryNotFound(GitHubError):
    """저장소나 Issue가 없을 때(HTTP 404)."""


class RateLimited(GitHubError):
    """호출 제한에 걸렸을 때(HTTP 403/429, 남은 호출 0)."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GitHubUnavailable(GitHubError):
    """네트워크 실패나 5xx 등 일시적 오류."""


def _raise_for_status(response: httpx.Response) -> None:
    """GitHub 응답 상태를 도메인 예외로 바꾼다."""

    status = response.status_code
    if 300 <= status < 400:
        raise GitHubError("GitHub 리디렉션을 차단했습니다.")
    if status == 404:
        raise RepositoryNotFound("요청한 저장소 또는 Issue를 찾을 수 없습니다.")
    if status in (403, 429):
        remaining = response.headers.get("X-RateLimit-Remaining")
        retry_after = response.headers.get("Retry-After")
        reset = response.headers.get("X-RateLimit-Reset")
        if status == 429 or remaining == "0" or retry_after:
            after = None
            if retry_after and retry_after.isdigit():
                after = int(retry_after)
            elif reset and reset.isdigit():
                after = int(reset)
            raise RateLimited(
                "GitHub API 호출 제한에 걸렸습니다. 잠시 후 다시 시도하세요.",
                retry_after=after,
            )
        # 권한 문제 등 그 외 403.
        raise GitHubError(f"GitHub 요청이 거부되었습니다(HTTP {status}).")
    if status >= 500:
        raise GitHubUnavailable(f"GitHub 서버 오류(HTTP {status}).")
    if status >= 400:
        raise GitHubError(f"GitHub 요청 실패(HTTP {status}).")


class GitHubClient:
    """얇은 httpx 래퍼. 테스트에서는 `transport`로 가짜 응답을 주입한다."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.issue_requests = self.comment_requests = 0
        self.raw_count = self.pr_count = self.pages_fetched = 0
        self.deadline = monotonic() + self.settings.collection_timeout
        self.cancelled: Callable[[], bool] = lambda: False
        # 취소·시간 제한·댓글 요청 예산·호출 제한처럼 이후 댓글 요청도 모두 실패하는 사유.
        # 이슈 목록 예산은 목록 수집만 멈추므로 여기에 넣지 않는다.
        self.halted: str | None = None
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.Client(
                base_url=self.settings.github_api_base,
                headers=self.settings.github_headers(),
                timeout=self.settings.request_timeout,
                transport=transport,
            )
            self._owns_client = True

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        if self.cancelled():
            raise self._halt(GitHubError("사용자가 수집을 취소했습니다."))
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise self._halt(GitHubUnavailable("수집 시간 제한에 도달했습니다."))
        if self.settings.github_api_base.rstrip("/") != "https://api.github.com":
            raise GitHubError("공개 GitHub API 주소를 확인해 주세요.")
        url = self.settings.github_api_base.rstrip("/") + path if path.startswith("/") else path
        if not url.startswith("https://api.github.com/"):
            raise GitHubError("허용되지 않은 GitHub 주소입니다.")
        if urlsplit(url).path.endswith("/comments"):
            if self.comment_requests >= self.settings.comment_pages:
                raise self._halt(GitHubError("댓글 요청 예산을 소진했습니다."))
            self.comment_requests += 1
        elif urlsplit(url).path.endswith("/issues"):
            if self.issue_requests >= self.settings.issue_pages:
                raise GitHubError("이슈 요청 예산을 소진했습니다.")
            self.issue_requests += 1
        try:
            response = self._client.get(
                url, params=params, timeout=min(self.settings.request_timeout, remaining),
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise GitHubUnavailable("GitHub 요청 시간이 초과되었습니다.") from exc
        except httpx.RequestError as exc:
            raise GitHubUnavailable("GitHub에 연결하지 못했습니다.") from exc
        try:
            _raise_for_status(response)
        except RateLimited as exc:
            raise self._halt(exc) from None
        return response

    def _halt(self, exc: GitHubError) -> GitHubError:
        """이후 요청도 실패할 사유를 기록하고 예외를 그대로 돌려준다."""

        self.halted = str(exc)
        return exc

    def pages(
        self, owner: str, repo: str, *, per_page: int, number: int | None = None
    ) -> Iterator[tuple[list[dict[str, Any]], bool]]:
        suffix = "/issues" if number is None else f"/issues/{number}/comments"
        path = f"/repos/{owner}/{repo}{suffix}"
        url = path
        params: dict[str, Any] | None = {"per_page": per_page, "page": 1}
        if number is None:
            params.update(state="all", sort="created", direction="desc")
        seen = set()
        numeric_path = None
        while True:
            response = self._get(url, params)
            seen.add(str(response.request.url))
            try:
                batch = response.json()
            except ValueError as exc:
                raise GitHubError("GitHub 목록 응답을 해석할 수 없습니다.") from exc
            if not isinstance(batch, list) or not all(isinstance(x, dict) for x in batch):
                raise GitHubError("잘못된 GitHub 목록 응답입니다.")
            if number is None:
                self.pages_fetched += 1
                self.raw_count += len(batch)
                self.pr_count += sum("pull_request" in x for x in batch)
            header = response.headers.get("Link", "")
            links = response.links
            next_link = links.get("next", {}).get("url")
            invalid = bool(header and (
                not links or any("rel" not in item for item in links.values())
                or re.search(r'rel\s*=\s*"?next', header, re.I) and not next_link
            ))
            yield batch, bool(next_link or invalid)
            if invalid:
                raise GitHubError("GitHub 다음 페이지 링크가 잘못되었습니다.")
            if not next_link:
                return
            try:
                link = urlsplit(next_link)
                canonical = str(httpx.URL(next_link))
            except (ValueError, httpx.InvalidURL) as exc:
                raise GitHubError("잘못된 페이지 주소입니다.") from exc
            if (link.scheme != "https" or link.netloc != "api.github.com" or link.fragment
                    or not link.query or canonical in seen):
                raise GitHubError("외부 또는 반복 페이지 링크를 차단했습니다.")
            # GitHub rewrites the owner/name route to a numeric repository ID.
            if link.path != path:
                if not re.fullmatch(r"/repositories/[0-9]+" + suffix, link.path):
                    raise GitHubError("다른 경로의 페이지 링크를 차단했습니다.")
                if numeric_path and link.path != numeric_path:
                    raise GitHubError("저장소가 바뀐 페이지 링크를 차단했습니다.")
                numeric_path = link.path
            url, params = next_link, None

    def get_issue(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        response = self._get(f"/repos/{owner}/{repo}/issues/{number}")
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubError("Issue 응답을 해석할 수 없습니다.") from exc
        if not isinstance(data, dict) or data.get("number") != number:
            raise GitHubError("Issue 번호가 일치하지 않습니다.")
        return data

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "GitHubClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
