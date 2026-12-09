// Glue between Img2Pos (screen -> FEN), the Bridge (Stockfish) and the overlay.
//
// Usage from electron/main.js (see docs/IMG2POS_INTEGRATION.md for the exact lines):
//   const { attachImg2Pos } = require('./img2pos-wire')
//   const img2pos = attachImg2Pos({ isDev, resourcesPath: process.resourcesPath, bridge, overlay, getSettings: () => gameSettings })
//   img2pos.enable()   // start the screen-capture source
//   img2pos.disable()  // stop it
//   // and from the Bridge onEval callback:  img2pos.handleEval(ev)

const { desktopCapturer, screen } = require('electron')
const { Img2Pos } = require('./img2pos')

// Axis-aligned box from the 4 recognised corners (TL, TR, BR, BL).
// Perspective is ignored: arrows assume a flat, upright board. A strongly
// angled 3D board will therefore be drawn slightly off.
function boundingBox(corners) {
  const xs = corners.map(c => c[0])
  const ys = corners.map(c => c[1])
  const x = Math.min(...xs), y = Math.min(...ys)
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y }
}

// Logistic win-probability from centipawns, as a 0-100 fill for the eval bar.
function fillFromEval(ev) {
  let cp = ev.mate !== undefined ? (ev.mate > 0 ? 10000 : -10000) : (ev.cp ?? 0)
  if (ev.turn === 'b') cp = -cp               // UCI scores are side-to-move; bar is White's
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1)
}

function scoreLabel(ev) {
  const white = ev.turn === 'b' ? -1 : 1
  if (ev.mate !== undefined) return `#${Math.abs(ev.mate)}`
  const v = (ev.cp ?? 0) * white / 100
  return (v > 0 ? '+' : '') + v.toFixed(1)
}

function attachImg2Pos({ isDev, resourcesPath, bridge, overlay, getSettings }) {
  let board = null // { x, y, w, h, flipped } in physical screen pixels

  async function captureFrame() {
    const display = screen.getPrimaryDisplay()
    const scale = display.scaleFactor || 1
    const width = Math.round(display.size.width * scale)
    const height = Math.round(display.size.height * scale)
    const sources = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width, height } })
    const source = sources.find(s => String(s.display_id) === String(display.id)) || sources[0]
    if (!source) return null
    return { dataUrl: source.thumbnail.toDataURL(), width, height, originX: display.bounds.x * scale, originY: display.bounds.y * scale }
  }

  const recognizer = new Img2Pos(isDev, resourcesPath, {
    captureFrame,
    onPosition: (fen) => {
      const s = getSettings?.() || {}
      bridge.evaluateFen(fen, s.depth || 18, 3)
    },
    onBoard: ({ corners, orientation }) => {
      const b = boundingBox(corners)
      board = { ...b, flipped: orientation === 'black' }
    },
    onStatus: (status) => bridge.onComponent?.(status),
  })

  // Called from the Bridge onEval callback.
  function handleEval(ev) {
    if (!board || !ev || ev.gameOver) return
    const moves = ev.multiPvMoves || []
    overlay.draw({
      visible: true,
      absolute: true,               // new overlay field: physical screen px, any foreground window
      flipped: board.flipped,
      viewX: board.x, viewY: board.y,
      width: board.w, height: board.h,
      dpr: 1,
      evalBar: { fillPercent: fillFromEval(ev), isFlipped: board.flipped, score: scoreLabel(ev) },
      arrows: moves.slice(0, 3).map(m => ({ from: m.slice(0, 2), to: m.slice(2, 4) })),
    })
  }

  return {
    enable: () => recognizer.enable(),
    disable: () => { recognizer.disable(); overlay.draw({ visible: false }) },
    setTurn: (t) => recognizer.setTurn(t),
    handleEval,
    kill: () => recognizer.kill(),
  }
}

module.exports = { attachImg2Pos, boundingBox, fillFromEval }
