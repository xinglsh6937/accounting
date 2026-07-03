import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发：Vite dev server 端口 5273，/api 代理到后端 9000
// 生产：构建到 dist/，由 FastAPI 静态挂载
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5273,
    proxy: {
      '/api': 'http://127.0.0.1:9000',
      '/health': 'http://127.0.0.1:9000',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
