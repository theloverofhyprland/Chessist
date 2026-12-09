"""OpenCV fallback for chessimg2pos.

This module does not try to OCR chess pieces. Instead it finds a likely board
quadrilateral in a cluttered or perspective-distorted screenshot, rectifies it
to a square image, and gives that cleaner image to the configured position
recognizer. This is useful for rendered games where the primary recognizer
cannot localise the board reliably.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

import cv2
import numpy as np
from PIL import Image


@dataclass
class BoardCandidate:
    corners: np.ndarray
    score: float


def _order_corners(points: np.ndarray) -> np.ndarray:
    """Return corners in top-left, top-right, bottom-right, bottom-left order."""
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    total = points.sum(axis=1)
    difference = np.diff(points, axis=1).reshape(-1)
    return np.array(
        [
            points[np.argmin(total)],
            points[np.argmin(difference)],
            points[np.argmax(total)],
            points[np.argmax(difference)],
        ],
        dtype=np.float32,
    )


def _right_angle_score(corners: np.ndarray) -> float:
    scores = []
    for index in range(4):
        previous = corners[(index - 1) % 4] - corners[index]
        following = corners[(index + 1) % 4] - corners[index]
        denominator = np.linalg.norm(previous) * np.linalg.norm(following)
        if denominator < 1e-6:
            return 0.0
        cosine = abs(float(np.dot(previous, following) / denominator))
        scores.append(max(0.0, 1.0 - cosine))
    return float(np.mean(scores))


def _warp(image_bgr: np.ndarray, corners: np.ndarray, size: int = 768) -> np.ndarray:
    destination = np.array(
        [[0, 0], [size - 1, 0], [size - 1, size - 1], [0, size - 1]],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(corners.astype(np.float32), destination)
    return cv2.warpPerspective(image_bgr, matrix, (size, size), flags=cv2.INTER_CUBIC)


def _checker_score(warped_bgr: np.ndarray) -> float:
    """Score an image for an 8x8 alternating-colour structure."""
    gray = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2GRAY)
    size = gray.shape[0]
    margin = max(1, size // 80)
    cell_means = np.empty((8, 8), dtype=np.float32)
    cell_texture = np.empty((8, 8), dtype=np.float32)

    for row in range(8):
        for column in range(8):
            y0, y1 = row * size // 8, (row + 1) * size // 8
            x0, x1 = column * size // 8, (column + 1) * size // 8
            cell = gray[y0 + margin:y1 - margin, x0 + margin:x1 - margin]
            if cell.size == 0:
                return 0.0
            cell_means[row, column] = float(cell.mean())
            cell_texture[row, column] = float(cell.std())

    parity = np.indices((8, 8)).sum(axis=0) % 2
    light = cell_means[parity == 0]
    dark = cell_means[parity == 1]
    alternation = abs(float(light.mean() - dark.mean())) / 70.0

    horizontal = np.abs(np.diff(cell_means, axis=1)).mean() / 55.0
    vertical = np.abs(np.diff(cell_means, axis=0)).mean() / 55.0
    boundary_contrast = float((horizontal + vertical) / 2.0)

    # Pieces add texture, but a completely noisy quadrilateral is unlikely to
    # be a board. Clamp this component so custom Roblox textures do not win by
    # noise alone.
    useful_texture = min(float(cell_texture.mean()) / 45.0, 1.0)
    return float(np.clip(0.55 * alternation + 0.35 * boundary_contrast + 0.10 * useful_texture, 0.0, 1.0))


def find_board(image: Image.Image) -> Optional[BoardCandidate]:
    """Find the best board-like quadrilateral in a PIL screenshot."""
    rgb = np.asarray(image.convert("RGB"))
    original = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    height, width = original.shape[:2]
    longest = max(width, height)
    scale = min(1.0, 1400.0 / longest)
    working = cv2.resize(original, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else original

    gray = cv2.cvtColor(working, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 7, 50, 50)
    edges = cv2.Canny(gray, 45, 135)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)

    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    frame_area = float(working.shape[0] * working.shape[1])
    candidates = []

    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:80]:
        area = float(cv2.contourArea(contour))
        if area < frame_area * 0.025 or area > frame_area * 0.98:
            continue
        perimeter = cv2.arcLength(contour, True)
        polygon = cv2.approxPolyDP(contour, 0.025 * perimeter, True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue

        corners = _order_corners(polygon.reshape(4, 2))
        sides = [np.linalg.norm(corners[(i + 1) % 4] - corners[i]) for i in range(4)]
        if min(sides) < 80 * scale:
            continue
        aspect = max(sides) / max(min(sides), 1e-6)
        if aspect > 2.2:
            continue

        angle_score = _right_angle_score(corners)
        warped = _warp(working, corners, 320)
        checker_score = _checker_score(warped)
        area_score = min(area / (frame_area * 0.35), 1.0)
        score = 0.58 * checker_score + 0.24 * angle_score + 0.18 * area_score
        candidates.append(BoardCandidate(corners=corners / scale, score=score))

    if not candidates:
        return None
    best = max(candidates, key=lambda candidate: candidate.score)
    return best if best.score >= 0.38 else None


def recognize_with_cv(
    image: Image.Image,
    predict_fn: Callable[..., Any],
    *,
    output_size: int = 768,
) -> dict:
    """Rectify a detected board and run chessimg2pos on the clean crop."""
    candidate = find_board(image)
    if candidate is None:
        return {"ok": False, "error": "OpenCV fallback could not locate an 8x8 board."}

    rgb = np.asarray(image.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    rectified = _warp(bgr, candidate.corners, output_size)
    rectified_pil = Image.fromarray(cv2.cvtColor(rectified, cv2.COLOR_BGR2RGB))
    result = predict_fn(rectified_pil, output_type="full")

    if isinstance(result, str):
        result = {"fen": result}
    if not isinstance(result, dict) or not result.get("fen"):
        return {"ok": False, "error": "Position recognizer rejected the rectified board."}

    return {
        "ok": True,
        "fen": result.get("fen"),
        "fen_as_drawn": result.get("fen_as_drawn"),
        "orientation": result.get("orientation"),
        "confidence": result.get("confidence"),
        "board_corners": candidate.corners.round(1).tolist(),
        "legality_changes": result.get("legality_changes"),
        "recognizer": "opencv-perspective-fallback",
        "fallback_board_score": round(candidate.score, 4),
    }
