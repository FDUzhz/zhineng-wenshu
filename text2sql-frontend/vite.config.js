import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 8000, // 将此处修改为你想要的端口号（例如 3000）
    open: true  // 可选：启动时自动在浏览器中打开
  }
})
