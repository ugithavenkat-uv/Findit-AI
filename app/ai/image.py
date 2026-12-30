"""MobileNetV2 image preprocessing and 1280-D feature extraction (SRS §7.1)."""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from PIL import Image, ImageOps
from torchvision import models, transforms

logger = logging.getLogger(__name__)

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)


class ImageModelUnavailable(RuntimeError):
    """Raised when MobileNetV2 is not loaded or inference fails."""


def load_mobilenet(image_size: int = 224) -> nn.Module:
    """Load pretrained MobileNetV2 and remove its classification layer.

    The resulting model outputs a 1280-dimensional feature vector.
    """
    weights = models.MobileNet_V2_Weights.IMAGENET1K_V1
    model = models.mobilenet_v2(weights=weights)
    # Keep everything except the final classifier (linear 1280 -> 1000).
    model.classifier = nn.Sequential(*list(model.classifier.children())[:-1])
    model.eval()
    # Verify feature dimension once at load time.
    with torch.no_grad():
        probe = model(torch.zeros(1, 3, image_size, image_size))
    if probe.numel() != 1280:
        raise RuntimeError(f"Expected 1280 image features, got {probe.numel()}")
    logger.info("Loaded MobileNetV2 (1280-D features, %dx%d)", image_size, image_size)
    return model


def build_preprocess(image_size: int = 224) -> transforms.Compose:
    """EXIF orientation, resize and ImageNet normalisation exactly as MobileNetV2 expects."""
    return transforms.Compose(
        [
            transforms.Resize((image_size, image_size)),
            transforms.ToTensor(),
            transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
        ]
    )


def preprocess_image(source, image_size: int = 224) -> torch.Tensor:
    """Read an image from path or bytes, correct EXIF orientation, and return a batch tensor."""
    try:
        if isinstance(source, (str, Path)):
            with Image.open(source) as raw:
                img = ImageOps.exif_transpose(raw).convert("RGB")
        else:
            with Image.open(BytesIO(source)) as raw:
                img = ImageOps.exif_transpose(raw).convert("RGB")
    except Exception as exc:
        raise ImageModelUnavailable(f"Could not decode image: {exc}") from exc
    tensor = build_preprocess(image_size)(img)
    return tensor.unsqueeze(0)


def extract_image_embedding(model: nn.Module, source, image_size: int = 224) -> np.ndarray:
    """Return a unit-normalised float32 1280-D embedding."""
    batch = preprocess_image(source, image_size)
    with torch.no_grad():
        features = model(batch).flatten().cpu().numpy().astype(np.float32)
    norm = float(np.linalg.norm(features))
    if norm <= 1e-12:
        raise ImageModelUnavailable("Zero-valued image embedding")
    return features / norm
