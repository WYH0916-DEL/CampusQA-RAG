// 主线程和 Worker 各有独立的 JS 环境，都需要 PDF.js 的兼容构建。
import { GlobalWorkerOptions, getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs'
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

export function openPdf(data: Uint8Array) {
  // PDF.js 会将缓冲区转移给 Worker，保留原字节供重试和页面切换使用。
  return getDocument({ data: new Uint8Array(data) })
}
