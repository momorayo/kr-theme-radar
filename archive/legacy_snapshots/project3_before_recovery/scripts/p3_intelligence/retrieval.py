"""Small transparent BM25 + RRF retriever; whitespace tokenization for v0.1."""
from dataclasses import dataclass
from collections import Counter
import math
import re

@dataclass(frozen=True)
class SourceDocument:
    doc_id: str
    title: str
    body: str
    published_at: str
    source_type: str

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.body}"

def tokenize(text: str) -> list[str]:
    # Deliberately simple baseline. Replace with evaluated Korean morphological tokenizer.
    return [t.lower() for t in re.findall(r"[가-힣A-Za-z0-9]+", text) if len(t) > 1]

def bm25_search(query: str, documents: list[SourceDocument], k1: float = 1.5,
                b: float = 0.75, limit: int = 10) -> list[tuple[str, float]]:
    q = set(tokenize(query))
    if not q or not documents:
        return []
    tokenized = [tokenize(d.text) for d in documents]
    avgdl = sum(map(len, tokenized)) / len(tokenized) or 1.0
    df = Counter()
    for tokens in tokenized:
        df.update(set(tokens))
    scores = []
    n = len(documents)
    for doc, tokens in zip(documents, tokenized):
        tf = Counter(tokens)
        score = 0.0
        dl = len(tokens)
        for term in q:
            if not tf[term]:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf[term] + k1 * (1 - b + b * dl / avgdl)
            score += idf * tf[term] * (k1 + 1) / denom
        if score > 0:
            scores.append((doc.doc_id, score))
    return sorted(scores, key=lambda x: (-x[1], x[0]))[:limit]

def reciprocal_rank_fusion(*ranked_lists: list[tuple[str, float]],
                           rank_constant: int = 60, limit: int = 10) -> list[tuple[str, float]]:
    fused: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, (doc_id, _score) in enumerate(ranked, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (rank_constant + rank)
    return sorted(fused.items(), key=lambda x: (-x[1], x[0]))[:limit]

def hybrid_search(query: str, documents: list[SourceDocument],
                  semantic_ranked: list[tuple[str, float]] | None = None,
                  limit: int = 10) -> list[tuple[str, float]]:
    """Semantic ranking is injected by a separately validated embedding adapter."""
    lexical = bm25_search(query, documents, limit=limit)
    return reciprocal_rank_fusion(lexical, semantic_ranked or [], limit=limit)
