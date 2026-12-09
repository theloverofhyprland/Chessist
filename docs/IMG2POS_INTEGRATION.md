# chessimg2pos integration: status and remaining patches

Branch: `feature/screen-capture-img2pos`. NOT built or run yet. Treat as a draft.

## Added in this branch
- `python/fen_server.py`, `python/requirements.txt`: sidecar wrapping chessimg2pos (screenshot -> FEN placement + board corners).
- `electron/img2pos.js`: spawns the sidecar, polls the screen, ignores low-confidence and unchanged frames.
- `electron/img2pos-wire.js`: screen capture, eval -> arrows/eval bar, overlay message.

## Still to apply by hand (existing files, not edited yet)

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

### 3. `overlay/Program.cs`: absolute screen mode (no browser needed)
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

### 4. `electron/main.js`
```js
const { attachImg2Pos } = require('./img2pos-wire')
// after bridge and overlay exist:
const img2pos = attachImg2Pos({ isDev, resourcesPath: process.resourcesPath, bridge, overlay, getSettings: () => gameSettings })
// inside the existing Bridge onEval callback, add:
img2pos.handleEval(data)
// expose a toggle: ipcMain.handle('img2pos:set', (_e, on) => on ? img2pos.enable() : img2pos.disable())
// and in preload.js: setScreenCapture: (on) => ipcRenderer.invoke('img2pos:set', on)
```

## Known limits
- Side to move is not in a picture. `Img2Pos` assumes White to move until `setTurn` is called; Stockfish will suggest moves for the wrong side otherwise. Detecting whose turn it is (compare consecutive positions) is not implemented.
- chessimg2pos was trained on flat 2D boards. Its author states photos of physical 3D sets are not supported, so a Roblox 3D board at an angle may be misread. Test before relying on it.
- Arrows use the board's bounding box, so perspective is ignored.
- Only the primary monitor is captured.
- Needs Python 3 on the machine: `pip install -r python/requirements.txt`. First run downloads about 170 MB of model weights.
- Using engine help against humans on Chess.com or Lichess breaks their rules and gets accounts banned.
