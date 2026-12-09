# chessimg2pos integration: status and remaining patches

Branch: `feature/screen-capture-img2pos`. NOT built or run end-to-end yet. Treat as a draft.

## Added in this branch

- `python/fen_server.py`: JSON-lines screenshot-to-FEN sidecar.
- `python/fallback_cv.py`: OpenCV fallback. It locates a board-like quadrilateral, corrects perspective, and retries chessimg2pos on the clean crop.
- `python/test_fallback_cv.py`: synthetic perspective-board and blank-frame tests.
- `python/requirements.txt`: chessimg2pos, Pillow, NumPy and headless OpenCV.
- `electron/img2pos.js`: spawns the sidecar, polls the screen, ignores low-confidence and unchanged frames.
- `electron/img2pos-wire.js`: screen capture, eval-to-arrows/eval bar, overlay message.

## Recognition order

1. Run chessimg2pos on the complete captured frame.
2. Accept it when it returns a FEN and confidence is at least `0.55`.
3. Otherwise use OpenCV to find the most board-like quadrilateral, perspective-warp it to 768x768, and run chessimg2pos again.
4. Return `recognizer: "opencv-perspective-fallback"` and `fallback_board_score` when fallback wins.
5. If fallback fails but the primary returned a low-confidence FEN, preserve that result; Electron's existing confidence filter rejects it.

Set `CHESSIST_CV_FALLBACK_CONFIDENCE` to change the server-side fallback threshold. This fallback improves board localisation and perspective handling. It is not an independent piece OCR model, so unusual Roblox piece models can still be misclassified.

## Still to apply to existing application files

### 1. `electron/bun-ws-worker.cjs`: let Electron send a FEN to Stockfish

In the `input.on('line', ...)` switch add:

```js
case 'evaluate-fen':
  if (validFen(command.fen) && validSearchSetting(command.depth, 30) && validSearchSetting(command.multiPv, 3)) {
    engine.evaluate(command.fen, command.depth, command.multiPv, false)
  }
  break
```

### 2. `electron/wsserver.js`: add a Bridge method

```js
evaluateFen(fen, depth = 18, multiPv = 3) {
  this._send({ type: 'evaluate-fen', fen, depth, multiPv })
}
```

### 3. `overlay/Program.cs`: absolute screen mode

In `WsMsg` add:

```csharp
[DataMember(Name = "absolute")] public bool Absolute;
```

In `Redraw()` replace the browser check and origin lookup with:

```csharp
IntPtr fg = GetForegroundWindow();
if (fg != _lastFgWnd) { _lastFgWnd = fg; _lastFgIsBrowser = IsActualBrowser(fg); }
if (!_state.Absolute && !_lastFgIsBrowser) { Blank(); return; }

var origin = new POINT { X = 0, Y = 0 };
if (!_state.Absolute)
{
    if (_cachedRenderWnd == IntPtr.Zero || !IsWindow(_cachedRenderWnd))
        _cachedRenderWnd = FindRenderWidget(fg);
    if (_cachedRenderWnd != IntPtr.Zero) ClientToScreen(_cachedRenderWnd, ref origin);
}
```

The overlay is already excluded from screen capture (`WDA_EXCLUDEFROMCAPTURE`), so it will not read its own arrows.

### 4. `electron/main.js` and `electron/preload.js`

```js
const { attachImg2Pos } = require('./img2pos-wire')
// after bridge and overlay exist:
const img2pos = attachImg2Pos({ isDev, resourcesPath: process.resourcesPath, bridge, overlay, getSettings: () => gameSettings })
// inside the existing Bridge onEval callback:
img2pos.handleEval(data)
// expose a toggle:
ipcMain.handle('img2pos:set', (_e, on) => on ? img2pos.enable() : img2pos.disable())
```

In `preload.js` expose `setScreenCapture: (on) => ipcRenderer.invoke('img2pos:set', on)`.

## Local checks

```powershell
clear-host
python -m pip install -r python/requirements.txt
python -m unittest python/test_fallback_cv.py
```

## Known limits

- Side to move is not visible in a single picture. `Img2Pos` assumes White until `setTurn` is called.
- The fallback corrects perspective but still relies on chessimg2pos to classify pieces.
- Roblox custom 3D figures may need a separate trained classifier and labelled screenshots.
- Arrows currently use a bounding box, so the overlay mapping itself still ignores perspective.
- Only the primary monitor is captured.
- Python 3 is required. Dependencies and model weights make the packaged application substantially larger.
- Engine help against humans can violate a platform's rules and lead to account penalties.
