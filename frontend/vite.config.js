import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// 默认避开常见的 5173 / 8000 端口冲突，并允许用环境变量覆盖：
//   VITE_PORT=5180  VITE_API_TARGET=http://127.0.0.1:8010
const frontendPort = Number(process.env.VITE_PORT || 5180)
const apiTarget = process.env.VITE_API_TARGET || 'http://127.0.0.1:8010'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: frontendPort,
    strictPort: true,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
})
