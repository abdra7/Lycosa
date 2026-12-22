"""Pluggable embedding backends (ADR-013).

- hashing (default): deterministic bag-of-words hash projection. No downloads,
  no heavy deps; relevance is keyword-level, in any script (ADR-055). Ideal for
  tests and air-gapped LANs; swap to fastembed for semantic quality.
- fastembed: ONNX MiniLM via the `fastembed` package (CPU-only, no torch).
  Model downloads on first use. Install with the [embeddings] extra.
"""

import hashlib
import math
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

# Bump when `keywords` changes what a text's words are: collections indexed by
# an older version are re-embedded from their stored text at startup.
KEYWORD_INDEX_VERSION = 2

# Accents, Arabic vowel marks and hamza, Japanese voicing: "café" = "cafe",
# "أحمد" = "احمد". Vowel signs that carry the word (Hindi, Thai) are kept.
_DROPPED_MARKS = (
    (0x0300, 0x036F),
    (0x0610, 0x061A),
    (0x064B, 0x065F),
    (0x0670, 0x0670),
    (0x06D6, 0x06ED),
    (0x3099, 0x309A),
)


class _Fold(dict[int, int | str | None]):
    """`str.translate` table, filled as characters are met: letters, digits and
    kept marks stay, dropped marks vanish, anything else separates words."""

    def __missing__(self, code: int) -> int | str | None:
        char = chr(code)
        category = unicodedata.category(char)
        value: int | str | None = " "
        if any(low <= code <= high for low, high in _DROPPED_MARKS):
            value = None
        elif category == "Nd":
            value = str(unicodedata.digit(char))  # ٣ and ３ are 3
        elif category[0] in "LNM":
            value = code
        self[code] = value
        return value


_FOLD = _Fold({ord("ى"): "ي", ord("ة"): "ه", ord("ـ"): None})

_STOP_WORDS_RAW = """
a about am an and any are as at be been being but by can could did do does doing for from had
has have he her hers him his how i if in into is it its just me my no not of on or our ours
please s she should so some such t than that the their them then there these they this those to
was we were what when where which who whom whose why will with would you your yours
من في على إلى الى عن مع هل ما ماذا متى اين أين كيف كم لماذا هو هي هم هذا هذه ذلك تلك التي
الذي الذين أن إن ان أو او ثم و ف ب ل ك لا لم لن قد كان كانت يكون تكون كل بعض أي اي بين عند
"""
_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
_CJK_RUN = re.compile(f"[{_CJK}]+|[^{_CJK}]+")
# the Arabic article, with the particles written onto it: المكتبة، والمكتبة، للمكتبة
_ARABIC_ARTICLE = re.compile(r"^[وف]?(?:[بك]?(?:ال)+|لل)(?=\w{3})")


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text).translate(_FOLD).casefold()
    words: list[str] = []
    for word in folded.split():
        for run in _CJK_RUN.findall(word):
            if len(run) > 1 and "\u3040" <= run[0] <= "\u9fff":
                words += [run[i : i + 2] for i in range(len(run) - 1)]  # no spaces to split at
            else:
                words.append(run)
    return words


_STOP_WORDS = frozenset(_words(_STOP_WORDS_RAW))


def _stem(word: str) -> str:
    """Just enough for the everyday mismatches: a plural or verb -s, and the
    Arabic article."""
    if "\u0600" <= word[0] <= "\u06ff":
        return _ARABIC_ARTICLE.sub("", word)
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def keywords(text: str) -> list[str]:
    """The words of a text that keyword search compares, in order. Common words
    are left out: they match everything, so they would decide the ranking. A
    text made only of common words keeps them."""
    words = _words(text)
    return [_stem(w) for w in words if w not in _STOP_WORDS] or words


def _weights(text: str) -> dict[str, float]:
    # a word's tenth use says little more than its first
    return {word: 1.0 + math.log(count) for word, count in Counter(keywords(text)).items()}


def _norm(weights: dict[str, float]) -> float:
    return math.sqrt(sum(w * w for w in weights.values()))


class KeywordQuery:
    """Scores passages against one question by the words they share (cosine).
    The hashed vectors approximate this and find the candidates; in 384 numbers
    unrelated words collide, so the final order comes from the words."""

    def __init__(self, query: str) -> None:
        self._text = query.casefold()
        self._weights = _weights(query)
        self._norm = _norm(self._weights)

    def _cosine(self, text: str) -> float:
        weights = _weights(text)
        shared = sum(w * weights.get(word, 0.0) for word, w in self._weights.items())
        return shared / (self._norm * _norm(weights)) if shared else 0.0

    def score(self, filename: str, text: str) -> tuple[float, float]:
        """(relevance, how much of it is the text's own). A question that names
        the file wants that file, whichever of its passages fit best."""
        own = self._cosine(text)
        if filename.casefold() in self._text:
            return max(self._cosine(filename), own), own
        return self._cosine(searchable_text(filename, text)), own


class EmbedderUnavailableError(RuntimeError):
    """The configured embedding backend cannot be used; message says how to fix it."""


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def searchable_text(filename: str, text: str) -> str:
    """What a chunk is found by: its text and its file's name, so "what does
    report.pdf say?" finds report.pdf."""
    return f"{filename}\n{text}"


class HashingEmbedder:
    name = "hashing"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for word, weight in _weights(text).items():
            digest = hashlib.md5(word.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            vector[index] += weight if digest[4] % 2 == 0 else -weight
        norm = math.sqrt(sum(v * v for v in vector))
        if norm > 0:
            vector = [v / norm for v in vector]
        return vector

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class FastEmbedEmbedder:
    name = "fastembed"
    dim = 384  # BAAI/bge-small-en-v1.5

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        try:
            from fastembed import TextEmbedding  # deferred: optional heavy dep
        except ImportError as exc:
            raise EmbedderUnavailableError(
                "fastembed is not installed — install the embeddings extra: "
                "pip install 'lycosa-backend[embeddings]'"
            ) from exc
        try:
            self._model = TextEmbedding(model_name=model)
        except Exception as exc:
            raise EmbedderUnavailableError(
                f"failed to load fastembed model {model!r} (first use downloads ~90 MB; "
                f"check the controller's internet access or pre-seed the model cache): {exc}"
            ) from exc

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts)]


@lru_cache
def get_embedder(name: str | None = None) -> Embedder:
    backend = name or get_settings().embedding_backend
    if backend == "hashing":
        return HashingEmbedder(dim=get_settings().embedding_dim)
    if backend == "fastembed":
        return FastEmbedEmbedder()
    raise ValueError(f"unknown embedding backend: {backend!r}")
