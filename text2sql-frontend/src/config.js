/**
 * API 基础地址配置。
 *
 * 切换部署环境时修改此常量即可全局生效。
 * 开发环境使用 localhost:8080，生产环境替换为实际服务器地址。
 */
const API_BASE =
  import.meta.env.VITE_API_BASE ||
  `${window.location.protocol}//${window.location.hostname}:8080`;

export default API_BASE;
