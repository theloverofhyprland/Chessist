#!/usr/bin/env python3
"""Chessist screenshot-to-FEN JSON-lines sidecar.

Primary recognition uses chessimg2pos. If it raises, returns no FEN, or reports
low confidence, an OpenCV fallback searches the screenshot for a board-like
quadrilateral, corrects its perspective, and retries recognition on the clean
square crop.

Requests:
    {"id":1,"type":"predict","path":"C:/frame.png"}
    {"id":2,"type":"predict","image_b64":"<base64 PNG/JPEG>"}
    {"id":3,"type":"ping"}

Responses include ``recognizer`` (``chessimg2pos`` or
``opencv-perspective-fallback``) and, for fallback results,
``fallback_board_score``. Only piece placement can be inferred from one frame;
side to move, castling rights and en-passant must be supplied by the caller.
"""

import base64
import io
import json
import os
import sys
import traceback

_predict_fn = None
_pil = None
_fallback_fn = None
_load_error = None

# A low-confidence primary result triggers the fallback. The Electron process
# still applies its own acceptance threshold before sending anything to
# Stockfish.
FALLBACK_CONFIDENCE = float(os.environ.get("CHESSIST_CV_FALLBACK_CONFIDENCE", "0.55"))


def _lazy_import():
    global _predict_fn, _pil, _fallback_fn, _load_error
    if _predict_fn is not None or _load_error is not None:
        return
    try:
        from chessimg2pos import predict_fen  # type: ignore
        from PIL import Image  # type: ignore
        from fallback_cv import recognize_with_cv
        _predict_fn = predict_fen
        _pil = Image
        _fallback_fn = recognize_with_cv
    except Exception as exc:  # pragma: no cover - environment dependent
        _load_error = (
            f"{exc.__class__.__name__}: {exc}. "
            "Install dependencies with: pip install -r python/requirements.txt"
        )


def _emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _read_image(req):
    if isinstance(req.get("path"), str) and req["path"]:
        image = _pil.open(req["path"])
    elif isinstance(req.get("image_b64"), str) and req["image_b64"]:
        try:
            raw = base64.b64decode(req["image_b64"], validate=True)
        except Exception as exc:
            raise ValueError(f"Invalid base64 image: {exc}") from exc
        image = _pil.open(io.BytesIO(raw))
    else:
        raise ValueError("Request needs 'path' or 'image_b64'.")
    image.load()
    return image.convert("RGB")


def _normalise_primary(result):
    if isinstance(result, str):
        return {
            "ok": True,
            "fen": result,
            "orientation": None,
            "confidence": None,
            "board_corners": None,
            "recognizer": "chessimg2pos",
        }
    if not isinstance(result, dict):
        return {"ok": False, "error": "chessimg2pos returned an unsupported result."}
    return {
        "ok": bool(result.get("fen")),
        "fen": result.get("fen"),
        "fen_as_drawn": result.get("fen_as_drawn"),
        "orientation": result.get("orientation"),
        "confidence": result.get("confidence"),
        "board_corners": result.get("board_corners"),
        "legality_changes": result.get("legality_changes"),
        "recognizer": "chessimg2pos",
    }


def _needs_fallback(result):
    if not result.get("ok") or not result.get("fen"):
        return True
    confidence = result.get("confidence")
    return isinstance(confidence, (int, float)) and confidence < FALLBACK_CONFIDENCE


def _predict(req):
    _lazy_import()
    if _load_error:
        return {"ok": False, "error": _load_error}

    try:
        image = _read_image(req)
    except Exception as exc:
        return {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}

    primary_error = None
    try:
        primary = _normalise_primary(_predict_fn(image, output_type="full"))
    except Exception as exc:
        primary_error = f"{exc.__class__.__name__}: {exc}"
        primary = {"ok": False, "error": primary_error, "recognizer": "chessimg2pos"}

    if not _needs_fallback(primary):
        return primary

    try:
        fallback = _fallback_fn(image, _predict_fn)
    except Exception as exc:
        fallback = {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"}

    if fallback.get("ok") and fallback.get("fen"):
        if primary_error:
            fallback["primary_error"] = primary_error
        elif primary.get("fen"):
            fallback["primary_confidence"] = primary.get("confidence")
        return fallback

    # Preserve a low-confidence primary result so Electron can apply its own
    # threshold and diagnostics can explain why fallback did not replace it.
    if primary.get("fen"):
        primary["fallback_error"] = fallback.get("error", "Fallback failed.")
        return primary

    return {
        "ok": False,
        "error": primary_error or primary.get("error", "Primary recognition failed."),
        "fallback_error": fallback.get("error", "Fallback failed."),
        "recognizer": "none",
    }


def _handle(line):
    try:
        req = json.loads(line)
    except Exception:
        return
    if not isinstance(req, dict):
        return

    request_id = req.get("id")
    request_type = req.get("type", "predict")
    try:
        if request_type == "ping":
            _emit({"id": request_id, "ok": True, "pong": True})
        elif request_type == "predict":
            response = _predict(req)
            response["id"] = request_id
            _emit(response)
        else:
            _emit({"id": request_id, "ok": False, "error": f"Unknown request type: {request_type}"})
    except Exception as exc:
        _emit({
            "id": request_id,
            "ok": False,
            "error": f"{exc.__class__.__name__}: {exc}",
            "trace": traceback.format_exc(limit=3),
        })


def main():
    _emit({"type": "ready", "pid": os.getpid(), "cv_fallback": True})
    for line in sys.stdin:
        line = line.strip()
        if line:
            _handle(line)


if __name__ == "__main__":
    main()
