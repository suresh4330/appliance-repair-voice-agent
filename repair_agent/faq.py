"""FAQ search (RAG): find the closest entries, then let the model pick the one that answers the question.

Entries are embedded on this machine with a small multilingual model, so a Hindi
question can match an English entry. Ten entries fit in memory; no vector database is needed.
"""

import json

import numpy as np
from fastembed import TextEmbedding

from repair_agent import config
from repair_agent.llm import Model

# Five of ten entries, because the small model ranks some Hindi questions lower.
TOP_K = 5
# Below this similarity nothing in the FAQ is related, so the model is not asked.
MIN_SCORE = 0.2


class Faq:
    def __init__(self):
        self.entries = json.loads((config.ROOT / "data" / "faq.json").read_text(encoding="utf-8"))
        self._embedder = TextEmbedding(config.EMBEDDING_MODEL, cache_dir=str(config.ROOT / ".model_cache"))
        # Only the questions are embedded, in both languages. This matched Hindi best.
        self._vectors = self._embed([f"{e['question']} {e['question_hi']}" for e in self.entries])

    def _embed(self, texts: list[str]) -> np.ndarray:
        vectors = np.array(list(self._embedder.embed(texts)))
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def search(self, question: str) -> list[dict]:
        """The closest entries, best first, each with its similarity score."""
        scores = self._vectors @ self._embed([question])[0]
        best = np.argsort(scores)[::-1][:TOP_K]
        return [
            {**self.entries[i], "score": round(float(scores[i]), 3)} for i in best if scores[i] >= MIN_SCORE
        ]


def find_answer(faq: Faq, model: Model, question: str) -> tuple[dict | None, list[dict]]:
    """Return the entry that answers the question, or None, and the entries that were searched."""
    entries = faq.search(question)
    if not entries:
        return None, entries
    match = model.match_question(question, entries)
    return next((entry for entry in entries if entry["id"] == match.entry_id), None), entries
