// Chessist screen-capture recognizer.
//
// Supervises the Python FEN sidecar (python/fen_server.py), the same way
// wsserver.js supervises the Bun worker and overlay.js supervises the C#
// overlay: spawn a child, exchange newline-delimited JSON, restart on crash.
//
// Flow, once per poll tick:
//   1. Grab a full-screen frame with Electron's desktopCapturer.
//   2. Send the PNG to the Python sidecar, which runs chessimg2pos.
//   3. Receive { fen (placement), orientation, board_corners (screen px) }.
//   4. Build a full FEN (append side-to-move) and hand it to the Bridge for
//      Stockfish, and hand the board_corners to the overlay for drawing.
//
// This is what lets Chessist read ANY visible board — another chess site, a
// desktop app, or a 3D game such as Roblox — instead of only chess.com /
// lichess DOM. Recognition is best-effort: a 3D/angled board or custom piece
// skins will lower confidence, and the caller should ignore low-confidence or
// unchanged frames.

const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const path = require('node:path')
const fs = require('node:fs')

const DEFAULT_POLL_MS = 700          // ~1.4 fps; CPU ONNX inference is the bound
const MIN_CONFIDENCE = 0.55          // ignore shaky recognitions
const REQUEST_TIMEOUT_MS = 8000

// Resolve a Python interpreter. In a packaged build we ship an embedded
// python/ runtime; in dev we fall back to the system interpreter.
function resolvePython(isDev, resourcesPath) {
  const embedded = path.join(resourcesPath || '', 'python', process.platform === 'win32' ? 'python.exe' : 'bin/python3')
  if (!isDev && fs.existsSync(embedded)) return embedded
  return process.platform === 'win32' ? 'python' : 'python3'
}

function scriptPath(isDev, resourcesPath) {
  const prod = path.join(resourcesPath || '', 'python', 'fen_server.py')
  const dev = path.join(__dirname, '..', 'python', 'fen_server.py')
  if (!isDev && fs.existsSync(prod)) return prod
  return dev
}

class Img2Pos {
  constructor(isDev, resourcesPath, {
    captureFrame,              // async () => { dataUrl, width, height } — provided by main
    onPosition,                // (fullFen) => void — forward to Bridge.evaluate
    onBoard,                   // ({ corners, orientation, width, height }) => void — overlay
    onStatus,                  // ({ img2posOk, message }) => void
    pollMs = DEFAULT_POLL_MS,
  } = {}) {
    this.python = resolvePython(isDev, resourcesPath)
    this.script = scriptPath(isDev, resourcesPath)
    this.captureFrame = captureFrame
    this.onPosition = onPosition
    this.onBoard = onBoard
    this.onStatus = onStatus
    this.pollMs = pollMs

    this.proc = null
    this.ready = false
    this.killed = false
    this.timer = null
    this.busy = false
    this.nextId = 1
    this.pending = new Map()
    this.lastFen = null
    this.turn = 'w'            // caller can flip this on each confirmed move
  }

  start() {
    if (this.killed || this.proc) return
    try {
      this.proc = spawn(this.python, [this.script], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] })
    } catch (e) {
      this.onStatus?.({ img2posOk: false, message: `Could not start Python: ${e.message}` })
      return
    }

    const lines = createInterface({ input: this.proc.stdout, crlfDelay: Infinity })
    lines.on('line', (line) => this._onLine(line))

    let stderr = ''
    this.proc.stderr.setEncoding('utf8').on('data', (c) => { stderr = (stderr + c).slice(-2048) })
    this.proc.on('error', (e) => this.onStatus?.({ img2posOk: false, message: e.message }))
    this.proc.on('close', (code, signal) => {
      this.ready = false
      this.proc = null
      for (const req of this.pending.values()) req.reject(new Error('FEN sidecar stopped.'))
      this.pending.clear()
      if (this.killed) return
      this.onStatus?.({ img2posOk: false, message: stderr.trim() || `FEN sidecar exited (${signal || code}).` })
      setTimeout(() => this.start(), 1500) // auto-restart, matching overlay.js
    })
  }

  _onLine(line) {
    let event
    try { event = JSON.parse(line) } catch { return }
    if (event.type === 'ready') {
      this.ready = true
      this.onStatus?.({ img2posOk: true, message: '' })
      return
    }
    const req = this.pending.get(event.id)
    if (!req) return
    this.pending.delete(event.id)
    if (event.ok) req.resolve(event)
    else req.reject(new Error(event.error || 'Recognition failed.'))
  }

  _send(req) {
    if (!this.proc || !this.proc.stdin.writable) return Promise.reject(new Error('FEN sidecar unavailable.'))
    const id = this.nextId++
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error('Recognition timed out.'))
      }, REQUEST_TIMEOUT_MS)
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timeout); resolve(v) },
        reject: (e) => { clearTimeout(timeout); reject(e) },
      })
      this.proc.stdin.write(JSON.stringify({ id, ...req }) + '\n')
    })
  }

  // Begin/stop the capture loop. Called when the user switches the
  // 'screen-capture' render source on or off.
  enable() {
    if (this.timer || this.killed) return
    this.start()
    this.timer = setInterval(() => this._tick(), this.pollMs)
  }

  disable() {
    clearInterval(this.timer)
    this.timer = null
  }

  async _tick() {
    if (this.busy || !this.ready || !this.captureFrame) return
    this.busy = true
    try {
      const frame = await this.captureFrame()
      if (!frame?.dataUrl) return
      // dataUrl is "data:image/png;base64,....."
      const b64 = frame.dataUrl.slice(frame.dataUrl.indexOf(',') + 1)
      const result = await this._send({ type: 'predict', image_b64: b64 })

      if (!result.fen) return
      if (typeof result.confidence === 'number' && result.confidence < MIN_CONFIDENCE) return

      const placement = result.fen.split(' ')[0]
      if (placement === this.lastFen) {
        // Same position: still refresh overlay anchor in case the board moved.
        if (result.board_corners) {
          this.onBoard?.({ corners: result.board_corners, orientation: result.orientation,
            width: frame.width, height: frame.height })
        }
        return
      }
      this.lastFen = placement

      const fullFen = `${placement} ${this.turn} - - 0 1`
      this.onPosition?.(fullFen)
      if (result.board_corners) {
        this.onBoard?.({ corners: result.board_corners, orientation: result.orientation,
          width: frame.width, height: frame.height })
      }
    } catch {
      // Transient recognition errors are expected (no board on screen, blur).
    } finally {
      this.busy = false
    }
  }

  setTurn(turn) { if (turn === 'w' || turn === 'b') this.turn = turn }

  kill() {
    this.killed = true
    this.disable()
    if (this.proc) {
      try { this.proc.stdin.end() } catch {}
      try { this.proc.kill() } catch {}
    }
  }
}

module.exports = { Img2Pos }
