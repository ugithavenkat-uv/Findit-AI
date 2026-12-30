"""Process-wide singleton holding the MobileNetV2 and Sentence Transformer models."""

from __future__ import annotations

import logging

import numpy as np

from app.ai.image import ImageModelUnavailable, extract_image_embedding, load_mobilenet
from app.ai.scoring import ScoringWeights
from app.ai.text import TextModelUnavailable, extract_text_embedding, load_text_model

logger = logging.getLogger(__name__)


class AIEngine:
    """Loads both AI models once when the Flask process starts.

    Embeddings are recorded with the model version that produced them so a model
    upgrade triggers re-indexing before comparisons (SRS §7.4).
    """

    def __init__(self, config):
        self.config = config
        self.image_model = None
        self.text_model = None
        self.image_ready = False
        self.text_ready = False
        self.load_error: str | None = None
        self.weights = ScoringWeights(
            image=float(config["IMAGE_WEIGHT"]),
            text=float(config["TEXT_WEIGHT"]),
            category=float(config["CATEGORY_WEIGHT"]),
            location=float(config["LOCATION_WEIGHT"]),
        )

    @property
    def matching_ready(self) -> bool:
        return self.image_ready and self.text_ready

    @property
    def image_version(self) -> str:
        return str(self.config["IMAGE_MODEL_VERSION"])

    @property
    def text_version(self) -> str:
        return str(self.config["TEXT_MODEL_VERSION"])

    def load(self) -> bool:
        """Called once in create_app(); never called per request."""
        try:
            self.image_model = load_mobilenet(int(self.config["IMAGE_SIZE"]))
            self.image_ready = True
        except Exception as exc:
            self.image_ready = False
            self.load_error = f"Image model: {exc}"
            logger.warning("MobileNetV2 unavailable: %s", exc)

        try:
            self.text_model = load_text_model(str(self.config["TEXT_MODEL_NAME"]))
            self.text_ready = True
        except Exception as exc:
            self.text_ready = False
            self.load_error = (self.load_error or "") + f" Text model: {exc}"
            logger.warning("Sentence Transformer unavailable: %s", exc)

        return self.matching_ready

    def embed_image(self, source) -> np.ndarray:
        if not self.image_ready or self.image_model is None:
            raise ImageModelUnavailable(self.load_error or "MobileNetV2 is not loaded")
        return extract_image_embedding(
            self.image_model, source, image_size=int(self.config["IMAGE_SIZE"])
        )

    def embed_text(self, title: str, description: str) -> np.ndarray:
        if not self.text_ready or self.text_model is None:
            raise TextModelUnavailable(self.load_error or "Sentence Transformer is not loaded")
        return extract_text_embedding(self.text_model, title, description)

    def embed_text_batch(self, texts: list[str]) -> list[np.ndarray]:
        """Batch-encode queries for the chatbot (same loaded model, no reload)."""
        if not self.text_ready or self.text_model is None:
            raise TextModelUnavailable(self.load_error or "Sentence Transformer is not loaded")
        vectors = self.text_model.encode(
            texts, convert_to_numpy=True, normalize_embeddings=True, batch_size=32
        )
        return [np.asarray(v, dtype=np.float32).reshape(-1) for v in vectors]
