"""Cosine similarity and weighted matching score (SRS §7.3)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ScoringWeights:
    image: float = 0.50
    text: float = 0.35
    category: float = 0.10
    location: float = 0.05


def cosine_similarity(a: bytes | np.ndarray, b: bytes | np.ndarray, dim: int | None = None) -> float:
    """Cosine similarity between stored float32 BLOBs or arrays; negatives become 0."""
    va = np.frombuffer(a, dtype=np.float32) if isinstance(a, (bytes, bytearray, memoryview)) else np.asarray(a, dtype=np.float32)
    vb = np.frombuffer(b, dtype=np.float32) if isinstance(b, (bytes, bytearray, memoryview)) else np.asarray(b, dtype=np.float32)
    if dim is not None and (va.size != dim or vb.size != dim):
        raise ValueError(f"Embedding dimension mismatch: expected {dim}, got {va.size} and {vb.size}")
    if va.size != vb.size or va.size == 0:
        raise ValueError("Embedding vectors are empty or have different lengths")
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(va, vb) / denom, 0.0, 1.0))


def category_similarity(category_a: str, category_b: str) -> float:
    """1 for identical categories, 0.5 when either is 'Other', otherwise 0 (SRS §7.3)."""
    if category_a == category_b:
        return 1.0
    if category_a == "Other" or category_b == "Other":
        return 0.5
    return 0.0


def location_similarity(location_a: str, location_b: str) -> float:
    """1 when locations match, otherwise 0 (items are often moved)."""
    return 1.0 if location_a == location_b else 0.0


def weighted_score(
    *,
    image_sim: float | None,
    text_sim: float,
    category_sim: float,
    location_sim: float,
    weights: ScoringWeights = ScoringWeights(),
) -> float:
    """Combine signals, renormalising when a lost report has no photo (SRS §7.3)."""
    if image_sim is None:
        total = weights.text + weights.category + weights.location
        if total <= 0:
            raise ValueError("Scoring weights must sum to a positive number")
        score = (
            (weights.text / total) * text_sim
            + (weights.category / total) * category_sim
            + (weights.location / total) * location_sim
        )
    else:
        total = weights.image + weights.text + weights.category + weights.location
        if total <= 0:
            raise ValueError("Scoring weights must sum to a positive number")
        score = (
            weights.image * image_sim
            + weights.text * text_sim
            + weights.category * category_sim
            + weights.location * location_sim
        ) / total
    return float(np.clip(score, 0.0, 1.0))
