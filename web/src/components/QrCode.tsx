import { useMemo } from 'react'
import { qrMatrix, qrPath } from '../lib/qr'

/** `text` as a QR code, drawn as one SVG path (no network, no canvas, nothing stored). Fixed black on white, whatever the theme: a scanner needs
 *  the contrast, and the quiet zone is part of the picture. Renders nothing when the text is too long for a code. */
export function QrCode({ text, label, size = 256 }: { text: string; label: string; size?: number }) {
  const shape = useMemo(() => {
    try {
      return qrPath(qrMatrix(text))
    } catch {
      return null
    }
  }, [text])
  if (!shape) return null
  return (
    <svg className="pv-qr" role="img" aria-label={label} viewBox={`0 0 ${shape.size} ${shape.size}`} width={size} height={size} shapeRendering="crispEdges">
      <rect width={shape.size} height={shape.size} fill="#fff" />
      <path d={shape.d} fill="#000" />
    </svg>
  )
}
