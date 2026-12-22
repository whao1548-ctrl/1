"""Two-dimensional geometry in image coordinates."""
from __future__ import annotations

import numpy as np


def image_point(point, width: int, height: int) -> np.ndarray:
    """Convert normalized landmarks to equal-scale image coordinates."""
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive")
    result = np.array([point.x * width, point.y * height], dtype=float)
    if not np.isfinite(result).all():
        raise ValueError("Invalid landmark coordinates")
    return result


def joint_angle(a, b, c) -> float:
    """Return the angle at B in degrees, or raise for invalid vectors."""
    a, b, c = (np.asarray(p, dtype=float) for p in (a, b, c))
    if a.shape != (2,) or b.shape != (2,) or c.shape != (2,):
        raise ValueError("Expected two-dimensional points")
    u, v = a - b, c - b
    denominator = np.linalg.norm(u) * np.linalg.norm(v)
    if not np.isfinite(denominator) or denominator < 1e-8:
        raise ValueError("Invalid or zero-length angle vector")
    cosine = np.clip(np.dot(u, v) / denominator, -1.0, 1.0)
    return float(np.degrees(np.arccos(cosine)))


def torso_inclination(shoulder, hip) -> float:
    """Return the angle from upward vertical to the hip-to-shoulder vector."""
    hip = np.asarray(hip, dtype=float)
    return joint_angle(hip + np.array([0.0, -1.0]), hip, shoulder)
