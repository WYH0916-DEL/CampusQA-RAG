import { fileURLToPath, URL } from 'node:url'

import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vueDevTools from 'vite-plugin-vue-devtools'

// Vite 配置参考：https://vite.dev/config/
export default defineConfig({
  plugins: [vue(), process.env.VITE_SCAFFOLD_PREVIEW !== 'true' && vueDevTools()],
  build: {
    rolldownOptions: {
      output: {
        // 生产静态服务将 .mjs 当作二进制文件，浏览器会拒绝启动模块 Worker。
        assetFileNames(asset) {
          if (asset.names.includes('pdf.worker.min.mjs')) return 'assets/pdf.worker.min-[hash].js'
          return 'assets/[name]-[hash][extname]'
        },
      },
    },
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      // 注意：必须先匹配管理端前缀 /api/v1/admin，再匹配通用前缀 /api/v1。
      '/api/v1/admin': {
        target: 'http://127.0.0.1:8002',
        changeOrigin: true,
      },
      '/api/v1': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
      },
      // 仅开发环境使用的存活探针；生产环境应由反向代理提供等价路由。
      '/user-livez': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        rewrite: () => '/livez',
      },
      '/ctr-livez': {
        target: 'http://127.0.0.1:8002',
        changeOrigin: true,
        rewrite: () => '/livez',
      },
    },
  },
})
