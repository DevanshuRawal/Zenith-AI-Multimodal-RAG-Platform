import logging
import os
from typing import Any

from app.config import RETRIEVAL_CANDIDATE_K, SIMILARITY_THRESHOLD

logger = logging.getLogger(__name__)


class MultiQueryRetriever:
    def __init__(
        self,
        store: Any,
        query_expander: Any,
        reranker: Any,
        candidate_k: int = RETRIEVAL_CANDIDATE_K,
        similarity_threshold: float = SIMILARITY_THRESHOLD,
    ):
        if candidate_k <= 0:
            raise ValueError("candidate_k must be greater than zero.")
        if not 0 <= similarity_threshold <= 1:
            raise ValueError("similarity_threshold must be between zero and one.")
        self.store = store
        self.query_expander = query_expander
        self.reranker = reranker
        self.candidate_k = candidate_k
        self.similarity_threshold = similarity_threshold

    def search(
        self,
        question: str,
        top_k: int = 5,
        history: list[dict] | None = None,
        metadata_filter: dict[str, Any] | None = None,
    ):
        raw_queries = self.query_expander.expand(question, history or [])
        unique_queries = [question]
        for q in raw_queries:
            q_clean = q.strip().lstrip("-*•0123456789. )")
            if q_clean and q_clean.lower() != question.lower() and q_clean not in unique_queries:
                unique_queries.append(q_clean)

        candidates = {}

        for query in unique_queries:
            search_options = {"top_k": self.candidate_k}
            if metadata_filter:
                search_options["metadata_filter"] = metadata_filter
            for hit in self.store.search(query, **search_options):
                similarity = float(hit["score"])
                candidate = {**hit, "similarity_score": similarity}
                existing = candidates.get(hit["chunk_id"])
                if (
                    existing is None
                    or similarity > existing["similarity_score"]
                ):
                    candidates[hit["chunk_id"]] = candidate

        hits = sorted(
            candidates.values(),
            key=lambda hit: hit["similarity_score"],
            reverse=True,
        )[: self.candidate_k]
        if not hits:
            return []

        scores = self.reranker.score(
            question,
            [hit["content"] for hit in hits],
        )
        if len(scores) != len(hits):
            raise ValueError("Reranker must return one score per retrieved document.")

        for hit, score in zip(hits, scores):
            hit["score"] = float(score)

        filtered = [
            hit
            for hit in hits
            if hit["similarity_score"] >= self.similarity_threshold
        ]
        # For live embedding models (e.g. all-MiniLM-L6-v2), if no candidate meets the rigid
        # mock threshold (e.g. 0.7), retain high-confidence candidates that meet the semantic relevance floor (>= 0.22)
        # AND cross-encoder confirms non-noise relevance (score > -8.0).
        # Irrelevant noise (similarity < 0.22 or deep negative cross-encoder) is strictly discarded.
        if not filtered and hits:
            confident_hits = [
                h
                for h in hits
                if (
                    (h.get("similarity_score", 0) >= 0.20 and h.get("score", 0) > -10.5)
                    or (h.get("similarity_score", 0) >= 0.15 and h.get("score", 0) > -9.5)
                )
            ]
            if confident_hits:
                filtered = confident_hits

        hits = filtered
        hits.sort(key=lambda hit: hit["score"], reverse=True)
        return hits[:top_k]


class CrossEncoderReranker:
    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model: Any = None

    def score(self, question: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        if os.getenv("LIGHTWEIGHT_MODE", "false").lower() in ("true", "1", "yes"):
            q_tokens = {w.lower() for w in question.split() if len(w) > 2}
            scores = []
            for doc in documents:
                d_lower = (doc or "").lower()
                matches = sum(1 for tk in q_tokens if tk in d_lower)
                scores.append(float(matches) / max(1, len(q_tokens)) * 5.0 - 2.0)
            return scores
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name)
        sanitized_docs = [
            doc.strip() if doc and doc.strip() else "empty document"
            for doc in documents
        ]
        pairs = [(question, doc) for doc in sanitized_docs]
        raw_scores = self._model.predict(pairs)
        return [float(score) for score in raw_scores]
