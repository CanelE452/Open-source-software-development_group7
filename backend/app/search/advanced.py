"""Snapshot-scoped retrieval and local cross-encoders. No evaluation inputs."""
import hashlib
import math
from dataclasses import asdict
from time import perf_counter

from .engine import SearchResponse, SearchHit
from .fusion import metadata_for
from .passages import InputWindow

INSTRUCTION = "Judge whether the issue describes the same software problem as the symptom reported by the user."
PREFIX = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query '
          'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
SUFFIX = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fuse(paths, depth, k):
    votes = {}
    for name, path in paths.items():
        for pos, n in enumerate(dict.fromkeys(n for n, _ in path), 1):
            if pos > depth:
                break
            votes.setdefault(n, {})[name] = pos
    scores = {n: math.fsum(1 / (k + v) for v in ranks.values()) for n, ranks in votes.items()}
    order = sorted(votes, key=lambda n: (-scores[n], min(votes[n].values()), n))
    return votes, scores, order


def document(issue, bodies):
    chosen = []
    for body in bodies:
        ev = body.get(issue.number)
        if not ev or ev.excerpt.strip() == issue.title.strip():
            continue
        if any(ev.excerpt == old.excerpt or
               ((ev.source_type, ev.comment_id) == (old.source_type, old.comment_id)
                and ev.start < old.end and old.start < ev.end) for old in chosen):
            continue
        chosen.append(ev)
    parts = [issue.title[:180]] + [ev.excerpt[:360] for ev in chosen]
    # Common conservative byte bound for unusually dense multilingual passages.
    while len('\n'.join(parts).encode()) > 1380:
        i = max(range(1, len(parts)), key=lambda j: len(parts[j].encode()))
        parts[i] = parts[i][:-16]
    text = '\n'.join(parts)
    trace = dict(hash=digest(text), text=text, title_cut=len(issue.title)-len(parts[0]),
                 cuts=[len(e.excerpt)-len(t) for e,t in zip(chosen,parts[1:])],
                 sources=[asdict(e) for e in chosen])
    return trace, chosen[0] if chosen else None


class LocalModels:
    def __init__(self, root, pool, kind):
        self.root, self.pool, self.kind = root, pool, kind
        self.loaded = {}
        self.batch = 12

    def load(self):
        import torch
        from transformers import (AutoTokenizer, AutoModelForCausalLM,
                                  AutoModelForSequenceClassification, AutoModelForSeq2SeqLM)
        for name, cls in [('opus', AutoModelForSeq2SeqLM), ('bge', AutoModelForSequenceClassification),
                          ('qwen', AutoModelForCausalLM)]:
            if name in self.loaded or not (name == self.kind or name == 'opus' and self.pool == 'KE50'):
                continue
            path = self.root / name
            kw = dict(local_files_only=True, trust_remote_code=False)
            tok = AutoTokenizer.from_pretrained(path, **kw)
            if name == 'qwen':
                tok.padding_side = 'left'
            model = cls.from_pretrained(path, weights_only=True, **kw,
                                        dtype=torch.float32 if name == 'opus' else torch.float16)
            self.loaded[name] = tok, model.eval().to('cuda')

    def translate(self, problem):
        import torch
        tok, model = self.loaded['opus']
        inputs = tok(problem, return_tensors='pt', truncation=False)
        if inputs.input_ids.size(1) > model.config.max_position_embeddings:
            raise ValueError("Translation input too long")
        with torch.inference_mode():
            ids = model.generate(**inputs.to('cuda'), num_beams=1, do_sample=False, max_new_tokens=192)
            text = tok.decode(ids[0], skip_special_tokens=True).strip()
        if not text:
            raise ValueError('Empty translation')
        return text

    def score(self, query, docs):
        import torch
        tok, model = self.loaded[self.kind]
        numbers = list(docs)
        texts = [docs[n]['text'] for n in numbers]
        if self.kind == 'bge':
            ids = tok([query]*len(texts), texts, truncation=False)['input_ids']
        else:
            yes, no = [tok.convert_tokens_to_ids(w) for w in ('yes','no')]
            def encode(text):
                return tok.encode(text, add_special_tokens=False)
            left, right = encode(PREFIX), encode(SUFFIX)
            ids = [left + encode(f'<Instruct>: {INSTRUCTION}\n<Query>: {query}\n<Document>: {t}') + right
                   for t in texts]
        pairs = sorted(zip(numbers,ids,strict=True), key=lambda x: (len(x[1]), x[0]))
        if len(pairs[-1][1]) > 2048:
            raise ValueError('Unexpected pair length')
        scores = {}
        i = 0
        with torch.inference_mode():
            while i < len(pairs):
                batch = pairs[i:i+self.batch]
                try:
                    data = tok.pad({'input_ids':[p for _,p in batch]}, padding=True,
                                   return_tensors='pt', verbose=False).to('cuda')
                    if self.kind == 'bge':
                        values = model(**data).logits.flatten().float().tolist()
                    else:
                        z = model(**data, use_cache=False, logits_to_keep=1).logits[:, -1].float()
                        values = (z[:,yes] - z[:,no]).tolist()
                        del z
                    del data
                except torch.cuda.OutOfMemoryError:
                    if self.batch == 1:
                        raise
                    self.batch = max(self.batch//2,1)
                    torch.cuda.empty_cache()
                    continue
                for (n,_), value in zip(batch, values, strict=True):
                    if not math.isfinite(value) or n in scores:
                        raise ValueError('Invalid reranker score')
                    scores[n] = value
                i += len(batch)
        if scores.keys() != docs.keys():
            raise ValueError('Missing reranker score')
        return scores, max(map(len,ids))


def retrieve(engines, models, snapshot, issues, problem, error, environment, top_k, mode):
    pool, kind = models.pool, models.kind
    docs = {x.number:x for x in issues}
    depth = {'K20':20,'K50':50,'KE50':50,'all':len(docs)}[pool]
    paths, spans, bodies, windows = {}, {}, [], {}
    models.load()
    start = perf_counter()
    translated = models.translate(problem) if pool == 'KE50' else None
    translate_ms = (perf_counter()-start)*1000 if translated else 0
    for suffix, text in [('',problem), ('_en',translated)]:
        if text is None:
            continue
        for name, engine in zip(('M','E'), engines, strict=True):
            inputs = InputWindow(engine.embedder).query(text, error, environment)
            if suffix and windows[name] == inputs:
                continue
            key = name+suffix
            windows[key] = inputs
            body = {}
            path, spans[key] = engine._semantic(snapshot, issues, text, error, environment,
                                               body if not suffix else None)
            if not suffix:
                bodies.append(body)
            paths[key] = path[:depth]
    votes, scores, order = fuse(paths, depth, 5 if kind == 'rrf5' else 60)
    cross = kind in ('qwen','bge')
    records, display, max_tokens = {}, {}, 0
    if cross:
        for n in order:
            records[n], display[n] = document(docs[n], bodies)
        trials = []
        for query in windows['M']:
            values, size = models.score(query, records)
            trials.append(values)
            max_tokens = max(max_tokens,size)
        scores = {n:math.fsum(s[n] for s in trials)/len(trials) for n in order}
        order.sort(key=lambda n:-scores[n])  # Stable tie break by RRF60 order
    hits = []
    for n in order[:top_k]:
        d = docs[n]
        priority = sorted(votes[n], key=votes[n].get)
        ev = display.get(n) or next((spans[k][n] for k in priority if n in spans[k]),None)
        hits.append(SearchHit(n,d.title,d.url,scores[n],'rerank' if cross else 'rank_fusion',
                              d.state,ev.with_context(d) if ev else None))
    meta = metadata_for(engines[0].embedder,engines[1].embedder,False)
    count = len(records)
    meta.update(fusion=pool, strategy=mode, scorer=kind, candidates=str(len(order)),
                rescored=str(count), translations=str(int(translated is not None)))
    trace = dict(paths=paths, votes=votes, scores=scores, order=order, documents=records, rescored=count,
                 translated=translated, translation_ms=translate_ms, windows=windows, max_tokens=max_tokens,
                 batch=models.batch, candidate_hash=digest(snapshot.repository+str(sorted(order))))
    return SearchResponse(snapshot.repository,snapshot,'semantic',hits,meta), trace

