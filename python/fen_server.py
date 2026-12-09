#!/usr/bin/env python3
"""
Chessist FEN sidecar.

Reads newline-delimited JSON requests on stdin and writes newline-delimited
JSON responses on stdout, so the Electron main process can talk to it the same
way it talks to the Bun worker and the C# overlay.

It wraps chessimg2pos (https://github.com/mdicio/chessimg2pos), which turns a
chessboard screenshot / photo into a FEN placement plus the board's pixel
corners. That is what lets Chessist read a board that is NOT chess.com or
lichess DOM: any visible board (another site, a desktop app, or a 3D game such
as Roblox) as long as it is reasonably flat and in view.

Protocol
--------
Request  (one JSON object per line):
    {"id": 1, "type": "predict", "path": "C:/.../frame.png"}
    {"id": 2, "type": "predict", "image_b64": "<base64 PNG/JPEG>"}
    {"id": 3, "type": "ping"}

Response (one JSON object per line):
    {"id": 1, "ok": true, "fen": "rnbqkbnr/...",
     "orientation": "white", "confidence": 0.993,
     "board_corners": [[x,y],[x,y],[x,y],[x,y]]}
    {"id": 1, "ok": false, "error": "message"}

The model (~170 MB) downloads once on first use to the chessimg2pos cache.
Side-to-move / castling / en-passant are NOT in a picture, so only the
placement field is returned; the caller appends " w - - 0 1" (or tracks turn
itself) before sending the FEN to Stockfish.
"""

import sys
import json
import base64
import io
import traceback

# Imported lazily so a missing dependency produces a clean JSON error on the
# first request instead of killing the process at startup.
_predict_fn = None
_pil = None
_load_error = None


def _lazy_import():
    global _predict_fn, _pil, _load_error
    if _predict_fn is not None or _load_error is not None:
        return
    try:
        from chessimg2pos import predict_fen  # type: ignore
        from PIL import Image  # type: ignore
        _predict_fn = predict_fen
        _pil = Image
    except Exception as exc:  # pragma: no cover - env dependent
        _load_error = (
            f"{exc.__class__.__name__}: {exc}. "
            "Install dependencies with: pip install -r python/requirements.txt"
        )


def _emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _predict(req):
    _lazy_import()
    if _load_error:
        return {"ok": False, "error": _load_error}

    source = None
    if isinstance(req.get("path"), str) and req["path"]:
        source = req["path"]
    elif isinstance(req.get("image_b64"), str) and req["image_b64"]:
        raw = base64.b64decode(req["image_b64"])
        source = _pil.open(io.BytesIO(raw))
    else:
        return {"ok": False, "error": "Request needs 'path' or 'image_b64'."}

    # output_type="full" returns placement + orientation + confidence + corners.
    result = _predict_fn(source, output_type="full")

    # chessimg2pos returns a dict in 'full' mode; be defensive about older
    # versions that may return just the FEN string.
    if isinstance(result, str):
        return {"ok": True, "fen": result, "orientation": None,
                "confidence": None, "board_corners": None}

    return {
        "ok": True,
        "fen": result.get("fen"),
        "fen_as_drawn": result.get("fen_as_drawn"),
        "orientation": result.get("orientation"),
        "confidence": result.get("confidence"),
        "board_corners": result.get("board_corners"),
        "legality_changes": result.get("legality_changes"),
    }


def _handle(line):
    try:
        req = json.loads(line)
    except Exception:
        return  # Ignore malformed lines, matching the Bun worker's behaviour.
    if not isinstance(req, dict):
        return

    rid = req.get("id")
    rtype = req.get("type", "predict")

    try:
        if rtype == "ping":
            _emit({"id": rid, "ok": True, "pong": True})
            return
        if rtype == "predict":
            resp = _predict(req)
            resp["id"] = rid
            _emit(resp)
            return
        _emit({"id": rid, "ok": False, "error": f"Unknown request type: {rtype}"})
    except Exception as exc:
        _emit({
            "id": rid,
            "ok": False,
            "error": f"{exc.__class__.__name__}: {exc}",
            "trace": traceback.format_exc(limit=3),
        })


def main():
    # Warm the model in the background so the first real request is fast.
    # Failures here are reported per-request, not fatal.
    _emit({"type": "ready", "pid": None})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        _handle(line)


if __name__ == "__main__":
    main()
