/**
 * 后端 charStart/charEnd/offset 使用 Unicode 码点，浏览器选区使用 UTF-16 code unit。
 * 所有换算统一走码点数组，避免 emoji 等增补平面字符导致位置偏移。
 */
export function codePointLength(text: string): number {
  return Array.from(text).length
}

export function utf16ToCodePointIndex(text: string, unitIndex: number): number {
  const clamped = Math.max(0, Math.min(unitIndex, text.length))
  return Array.from(text.slice(0, clamped)).length
}

export function codePointToUtf16Index(text: string, codePointIndex: number): number {
  const codePoints = Array.from(text)
  const clamped = Math.max(0, Math.min(codePointIndex, codePoints.length))
  let units = 0
  for (let index = 0; index < clamped; index += 1) {
    units += codePoints[index]?.length ?? 0
  }
  return units
}

export function sliceByCodePoints(text: string, start: number, end?: number): string {
  return Array.from(text).slice(start, end).join('')
}
