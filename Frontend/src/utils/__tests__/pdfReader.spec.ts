// @vitest-environment node
import { readFile } from 'node:fs/promises'
import { build } from 'vite'
import { expect, test } from 'vitest'

test('生产阅读器引用实际输出的 .js Worker，兼容未配置 .mjs 类型的服务器', async () => {
  const result = await build({
    logLevel: 'silent',
    build: {
      write: false,
      rolldownOptions: {
        input: 'src/utils/pdfReader.ts',
        external: ['pdfjs-dist/legacy/build/pdf.mjs'],
        preserveEntrySignatures: 'strict',
      },
    },
  })
  const outputs = (Array.isArray(result) ? result : [result]).flatMap((item) =>
    'output' in item ? item.output : [],
  )
  const worker = outputs.find((item) => item.fileName.startsWith('assets/pdf.worker.'))
  expect(worker?.fileName).toMatch(/\.js$/)
  const entry = outputs.find((item) => item.type === 'chunk' && item.isEntry)
  expect(entry?.type === 'chunk' && entry.code).toContain(`/${worker?.fileName}`)
}, 20_000)

test('没有原生 toHex 时，PDF.js 仍能解析资助办法并生成三页绘制指令', async () => {
  const sample = new URL(
    '../../../../docs/corpus/batch3-agent/files/B3-031_东莞理工学院本科学生资助工作实施办法.pdf',
    import.meta.url,
  )
  const data = new Uint8Array(await readFile(sample))
  const original = Object.getOwnPropertyDescriptor(Uint8Array.prototype, 'toHex')
  Reflect.deleteProperty(Uint8Array.prototype, 'toHex')
  try {
    const { openPdf } = await import('@/utils/pdfReader')
    const { GlobalWorkerOptions } = await import('pdfjs-dist/legacy/build/pdf.mjs')
    // Node 使用同线程 Worker，按 PDF.js 所在目录解析模块，不能直接访问 Vite 的资源 URL。
    const assetUrl = GlobalWorkerOptions.workerSrc
    GlobalWorkerOptions.workerSrc = `./${assetUrl.split('/').pop()}`
    const task = openPdf(data)
    try {
      const doc = await task.promise
      expect(doc.numPages).toBe(3)
      for (let i = 1; i <= doc.numPages; i++) {
        const page = await doc.getPage(i)
        expect((await page.getOperatorList()).fnArray.length).toBeGreaterThan(0)
      }
      expect(data.byteLength).toBeGreaterThan(0)
    } finally {
      GlobalWorkerOptions.workerSrc = assetUrl
      await task.destroy()
    }
  } finally {
    if (original) Object.defineProperty(Uint8Array.prototype, 'toHex', original)
    else Reflect.deleteProperty(Uint8Array.prototype, 'toHex')
  }
})
