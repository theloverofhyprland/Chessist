# chessimg2pos integration

Screen-capture recognition lets the overlay read a board that is not on chess.com or lichess (another site, a desktop app, a game such as Roblox).

## Status

Wired into the app on branch `feature/wire-img2pos`. CI compiles it, but nobody has run it end to end yet. Treat it as experimental.

## How it works

1. `electron/img2pos-wire.js` captures the primary monitor with Electron's `desktopCapturer`.
2. `electron/img2pos.js` sends the frame to `python/fen_server.py` (JSON lines over stdin/stdout).
3. The sidecar runs chessimg2pos on the full frame. If it fails or confidence is below `0.55`, `python/fallback_cv.py` finds a board-like quadrilateral with OpenCV, corrects perspective, and retries.
4. Electron sends the FEN to Stockfish with `Bridge.evaluateFen()` (`evaluate-fen` command in `electron/bun-ws-worker.cjs`).
5. `handleEval` draws arrows and an eval bar through the overlay in `absolute` mode (`overlay/Program.cs`), which draws over any foreground window, not only browsers.

The overlay window is excluded from screen capture (`WDA_EXCLUDEFROMCAPTURE`), so it does not read its own arrows.

## Turning it on

The renderer API is `window.chessist.setScreenCapture(true | false)` and `getScreenCapture()`. There is no button in the UI yet. Until one is added, toggle it from DevTools (`window.chessist.setScreenCapture(true)`).

## Requirements

Python 3 must be installed and on PATH. Packaged builds ship the `.py` files but not a Python runtime:

```powershell
clear-host
python -m pip install -r python/requirements.txt
```

## Local checks

Run the test from inside the `python` folder so the `fallback_cv` import resolves:

```powershell
clear-host
cd python
python -m unittest test_fallback_cv
```

## Known limits

- Side to move is not visible in one picture. `Img2Pos` assumes White until `setTurn` is called.
- The fallback fixes board localisation and perspective. It does not replace the piece classifier, so unusual Roblox piece models can be misread. They may need a trained classifier and labelled screenshots.
- Arrows use a bounding box, so the overlay ignores perspective. An angled 3D board is drawn slightly off.
- Only the primary monitor is captured.
- Castling rights and en passant are sent as `-`.
- Engine help against humans can violate a platform's rules and lead to account penalties.
