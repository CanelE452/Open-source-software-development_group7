"""Issue-level reciprocal rank fusion over an immutable repository snapshot."""
import math
from collections import defaultdict
from dataclasses import dataclass

from backend.app.search.engine import RRF_K, SearchEngine, SearchHit, SearchResponse


def fuse(rank_lists, *, full=False):
    terms = defaultdict(dict)
    for path, ranking in enumerate(rank_lists):
        seen = set()
        for key in ranking:
            if key in seen:
                continue
            seen.add(key)
            position = len(seen)
            terms[key][path] = position
            if not full and position == 20:
                break
    scores = {key: math.fsum(1 / (RRF_K + pos) for pos in parts.values())
              for key, parts in terms.items()}

    def order(key):
        best = 0 if full else min(terms[key].values())
        return -scores[key], best, key

    return sorted(terms, key=order), scores, terms


@dataclass
class PathResult:
    name: str
    scores: list
    evidence: dict


def combine(snapshot, issues, paths, top_k, model, *, full=False):
    repository = snapshot.repository
    docs = {d.number: d for d in issues}
    keys, scores, terms = fuse(
        [[(repository, n) for n, _ in path.scores] for path in paths], full=full
    )
    hits = []
    for key in keys[:top_k]:
        _, n = key
        d = docs[n]
        priority = [1, 0] if full else sorted(terms[key], key=lambda i: (terms[key][i], i))
        ev = next((paths[i].evidence[n] for i in priority if n in paths[i].evidence), None)
        hits.append(SearchHit(n, d.title, d.url, scores[key], "rank_fusion", d.state,
                              ev.with_context(d) if ev else None))
    return SearchResponse(repository, snapshot, "semantic", hits, model), terms


def run_path(engine, snapshot, issues, problem, error, environment, name):
    ranking, evidence = engine._semantic(snapshot, issues, problem, error, environment)
    return PathResult(name, ranking, evidence)


def metadata_for(mini, e5, full):
    return {"model_id": mini.model_id, "model_revision": mini.model_revision,
            "secondary_model_id": e5.model_id, "secondary_model_revision": e5.model_revision,
            "fusion": "full" if full else "top20"}

