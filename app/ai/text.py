"""Sentence Transformers text embeddings (SRS §7.1)."""

from __future__ import annotations

import logging
import re

import numpy as np
from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)


class TextModelUnavailable(RuntimeError):
    """Raised when the sentence embedding model is not loaded or inference fails."""


def clean_report_text(title: str, description: str) -> str:
    """Join the title and public description and collapse extra whitespace."""
    combined = f"{title or ''} {description or ''}"
    return re.sub(r"\s+", " ", combined).strip()


def load_text_model(model_name: str) -> SentenceTransformer:
    """Load cached weights offline first; download only when not yet cached.

    Avoids slow Hugging Face HEAD requests on every server start (SRS §7.6,
    NFR-03) while still supporting first-time model download at build time.
    """
    logger.info("Loading Sentence Transformer model: %s", model_name)
    try:
        model = SentenceTransformer(model_name, local_files_only=True)
    except Exception:
        logger.info("Cached model not found; downloading %s", model_name)
        model = SentenceTransformer(model_name)
    dim = model.get_sentence_embedding_dimension()
    if dim != 384:
        raise RuntimeError(f"Expected 384-D text embeddings, model returned {dim}")
    logger.info("Loaded %s (384-D features)", model_name)
    return model


def extract_text_embedding(model: SentenceTransformer, title: str, description: str) -> np.ndarray:
    """Return a unit-normalised float32 384-D embedding of title + public description."""
    text = clean_report_text(title, description)
    if not text:
        raise TextModelUnavailable("Cannot embed an empty title and description")
    vector = model.encode(text, convert_to_numpy=True, normalize_embeddings=True)
    vector = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        raise TextModelUnavailable("Zero-valued text embedding")
    return vector / norm
