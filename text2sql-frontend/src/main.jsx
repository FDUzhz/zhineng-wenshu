/**
 * React 应用入口文件。
 *
 * 将 App 根组件挂载到 DOM 的 #root 节点，
 * 使用 React.StrictMode 开启开发时的额外检查（双重渲染、过时 API 警告等）。
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
