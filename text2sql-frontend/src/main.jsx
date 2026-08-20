/**
 * React 应用入口文件。
 *
 * 将 App 根组件挂载到 DOM 的 #root 节点。
 * 通过 ConfigProvider 注入 antd v6 全局主题与中文本地化，
 * 保证全站（含管理后台）视觉统一、组件文案中文化。
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import './index.css'
import App from './App.jsx'

const appTheme = {
  token: {
    colorPrimary: '#1677ff',
    borderRadius: 6,
    colorText: '#1f2937',
    colorTextSecondary: '#667085',
    fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif'
  },
  components: {
    Card: {
      headerBg: '#fafafa',
      borderRadiusLG: 12
    },
    Table: {
      headerBg: '#f7f8fa',
      headerColor: '#475467',
      rowHoverBg: '#f5f9ff',
      borderColor: '#ececf1'
    },
    Tabs: {
      itemSelectedColor: '#1677ff',
      inkBarColor: '#1677ff'
    },
    Modal: {
      borderRadiusLG: 14
    },
    Button: {
      borderRadius: 6
    }
  }
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ConfigProvider locale={zhCN} theme={appTheme}>
      <App />
    </ConfigProvider>
  </StrictMode>,
)
