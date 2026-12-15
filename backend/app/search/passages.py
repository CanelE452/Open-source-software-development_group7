"""Map token-bounded inputs back to exact offsets in a single GitHub source."""

import re
import unicodedata
from dataclasses import dataclass, replace

from backend.app.search.embeddings import E5_MODEL_ID
from backend.app.storage import Issue


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


@dataclass(frozen=True)
class Evidence:
    source_type: str
    comment_id: int | None
    url: str
    start: int
    end: int
    excerpt: str
    before: str = ""
    after: str = ""

    def with_context(self, issue: Issue) -> "Evidence":
        if self.source_type == "title" or len(self.excerpt) >= 160:
            return self
        for kind, cid, url, raw in sources(issue):
            if (kind, cid, url) == (self.source_type, self.comment_id, self.url):
                return replace(self, before=raw[max(0, self.start - 100):self.start],
                               after=raw[self.end:self.end + 240])
        raise ValueError("Evidence source missing from snapshot")


def sources(issue: Issue):
    yield "title", None, issue.url, issue.title
    yield "issue_body", None, issue.url, issue.body
    for comment in sorted(issue.comments, key=lambda x: x.id):
        yield "comment", comment.id, comment.url, comment.body


def _blocks(text: str):
    """Keep fenced logs together and split prose before collapsing whitespace."""
    start = pos = 0
    fence = None
    for line in text.splitlines(keepends=True):
        marker = line.lstrip()[:3]
        if fence:
            if marker == fence:
                yield start, pos + len(line)
                fence = None
                start = pos + len(line)
        elif marker in ("```", "~~~"):
            yield start, pos
            start, fence = pos, marker
        elif not line.strip():
            yield start, pos
            start = pos + len(line)
        elif re.match(r"^\s*(?:#{1,6} |Traceback |[\w.]+(?:Error|Exception):)", line):
            yield start, pos
            start = pos
        pos += len(line)
    yield start, len(text)


class InputWindow:
    def __init__(self, embedder):
        self.e5 = embedder.model_id == E5_MODEL_ID
        if hasattr(embedder, "token_window"):
            self.tokenizer, self.limit = embedder.token_window()
        else:
            self.tokenizer, self.limit = None, 512 if self.e5 else 128

    def _offsets(self, text):
        if self.tokenizer is None:
            return [m.span() for m in re.finditer(r"\S+", text)]
        return self.tokenizer(text, add_special_tokens=False, return_offsets_mapping=True,
                              truncation=False, verbose=False)["offset_mapping"]

    def _fits(self, text):
        if self.tokenizer is None:
            return len(self._offsets(text)) + 2 <= self.limit
        ids = self.tokenizer(text, add_special_tokens=True, truncation=False, verbose=False)["input_ids"]
        return len(ids) <= self.limit

    def _windows(self, raw, prefix):
        offsets = self._offsets(raw)
        if not offsets:
            return
        # Token boundaries can shift after slicing, normalization or adding a title.
        capacity = self.limit - len(self._offsets(prefix)) - 2
        if capacity < 1:
            raise ValueError("Embedding input has no space for a passage")
        first = 0
        while first < len(offsets):
            stop = min(first + capacity, len(offsets))
            start = offsets[first][0] if first else 0
            while stop > first:
                end = offsets[stop - 1][1] if stop < len(offsets) else len(raw)
                body = normalize(raw[start:end])
                if body and self._fits(prefix + body):
                    yield start, end, prefix + body
                    break
                stop -= 1
            else:
                raise ValueError("Embedding token limit exceeded")
            if stop == len(offsets):
                break
            first = stop - min(16, (stop - first) // 5)

    def query(self, problem, error, environment):
        prefix = "query: " if self.e5 else ""
        parts = [text for _, _, text in self._windows(problem, prefix)]
        if not parts:
            raise ValueError("Embedding query has no tokens")
        for extra in (error, environment):
            extra = normalize(extra)
            if extra:
                prefix = parts[0] + "\n"
                offsets = self._offsets(extra)
                low, high = 0, min(self.limit, len(offsets))
                while low < high:
                    mid = (low + high + 1) // 2
                    if self._fits(prefix + extra[:offsets[mid - 1][1]]):
                        low = mid
                    else:
                        high = mid - 1
                if low:
                    parts[0] = prefix + extra[:offsets[low - 1][1]]
        return parts

    def documents(self, issue):
        prefix = "passage: " if self.e5 else ""
        title = normalize(issue.title)
        offsets = self._offsets(title)
        if len(offsets) > 24:
            title = title[:offsets[23][1]]
        for kind, cid, url, raw in sources(issue):
            context = prefix if kind == "title" else prefix + title + "\n"
            for lo, hi in _blocks(raw):
                block = raw[lo:hi]
                lo += len(block) - len(block.lstrip())
                block = block.strip()
                if not block:
                    continue
                for start, end, text in self._windows(block, context):
                    evidence = Evidence(kind, cid, url, lo + start, lo + end, raw[lo + start:lo + end])
                    yield text, evidence
