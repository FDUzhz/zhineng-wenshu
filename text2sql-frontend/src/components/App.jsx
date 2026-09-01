/**
 * 应用根组件——Text2SQL SaaS 平台的核心 Shell。
 *
 * 职责总览：
 * - 登录/认证：JWT 令牌管理、Axios 拦截器、登录表单、角色路由分发
 * - 数据源管理：连接远程数据库（MySQL/PostgreSQL/SQLServer/ClickHouse/SQLite/CSV）、
 *   快速切换已保存数据源、数据资产管家（表结构同步）
 * - 知识库管理：问答对训练数据、业务规则文档（企业/全局）、语义搜索
 * - 会话管理：云端同步的对话记录、新建/删除/重命名/清空/置顶
 * - 看板管理：云端同步的图表看板、图表与源对话的联动同步
 * - 系统中央控制台：用户池管理、AI 引擎池配置、安全熔断设置、RBAC 权限树
 * - LLM 切换：用户级 LLM 选择和全局限流
 *
 * 角色路由：
 * - 未登录 → 登录表单
 * - platform_admin → PlatformAdmin 专属后台
 * - admin / workspace_admin / user → 主工作区（数据探索 + 全局看板）
 */
import React, { useState, useEffect, useRef } from 'react';
import { Layout, Menu, Button, Typography, Space, Popover, Radio,
  Tooltip, Dropdown, Modal, Input, message, Form, Checkbox,
  Select, Table, Popconfirm, Card, Row, Col, Tag, Divider, Tabs } from 'antd';
import {
  MessageOutlined, DashboardOutlined, PlusOutlined,
  SettingOutlined, UserOutlined, DatabaseOutlined, BookOutlined,
  MoreOutlined, EditOutlined, DeleteOutlined, PushpinOutlined, BulbOutlined,
  ClearOutlined, LockOutlined, SafetyCertificateOutlined, ApiOutlined,
  PlayCircleOutlined, TeamOutlined, UserAddOutlined, AppstoreAddOutlined,
  DownloadOutlined, EyeOutlined
} from '@ant-design/icons';
import axios from 'axios';
import MainWorkspace, { WorkspaceErrorBoundary } from './components/MainWorkspace';
import Dashboard from './components/Dashboard';
import PlatformAdmin from './components/PlatformAdmin';

const { Header, Sider, Content } = Layout;
const { Title } = Typography;

import API_BASE from './config';

/**
 * Axios 请求拦截器——自动附加 JWT Bearer Token。
 */
axios.interceptors.request.use((config) => {
  const token = localStorage.getItem('accessToken');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
}, (error) => {
  return Promise.reject(error);
});

/**
 * Axios 响应拦截器——401 时自动清除登录态并刷新页面。
 */
axios.interceptors.response.use(response => response, error => {
  if (error.response && error.response.status === 401) {
    localStorage.removeItem('currentUser');
    localStorage.removeItem('accessToken');
    window.location.reload();
  }
  return Promise.reject(error);
});

/**
 * 可展开/收起的内容容器组件。
 *
 * 当文本超过 100 字符或超过 2 行时，显示展开/收起按钮。
 * 收起时通过 scrollTop 复位确保内容从顶部开始显示。
 *
 * @param {string} text - 要展示的文本内容
 */
const ExpandableContent = ({ text }) => {
  const [expanded, setExpanded] = useState(false);
  const contentRef = useRef(null);
  const isLong = text && (text.length > 100 || text.split('\n').length > 2);

  // 收起时将滚动位置复位到顶部
  useEffect(() => {
    if (!expanded && contentRef.current) {
      setTimeout(() => { contentRef.current.scrollTop = 0; }, 50);
    }
  }, [expanded]);

  return (
    <div style={{ background: '#f5f7fa', padding: '12px', borderRadius: '6px', border: '1px solid #e5e7eb' }}>
      <div
        ref={contentRef}
        style={{
          maxHeight: expanded ? '250px' : '60px',
          overflowY: expanded ? 'auto' : 'hidden',
          whiteSpace: 'pre-wrap',
          fontSize: '13px',
          color: '#333',
          fontFamily: 'monospace',
          transition: 'max-height 0.3s ease'
        }}
      >
        {text}
      </div>
      {isLong && (
        <div style={{ marginTop: '8px', textAlign: 'right', borderTop: expanded ? '1px dashed #d9d9d9' : 'none', paddingTop: expanded ? '8px' : '0' }}>
          <Button type="link" size="small" onClick={() => setExpanded(!expanded)} style={{ padding: 0 }}>
            {expanded ? '▲ 收起内容' : '▼ 展开阅读全部'}
          </Button>
        </div>
      )}
    </div>
  );
};

export default function App() {
  const [currentUser, setCurrentUser] = useState(() => {
    const saved = localStorage.getItem('currentUser');
    return saved ? JSON.parse(saved) : null;
  });
  const [rbacData, setRbacData] = useState({ admin: [], workspace_admin: [], user: [] });

  /**
   * 检查当前用户是否拥有指定功能权限。
   *
   * admin 角色拥有全部权限（直接返回 true），
   * 其他角色从 rbacData 中读取该角色的权限列表进行匹配。
   *
   * @param {string} featureKey - 功能标识（如 "manage_db", "view_sql"）
   * @returns {boolean} 是否授权
   */
  const checkPermission = (featureKey) => {
    if (!currentUser) return false;
    if (currentUser.role === 'admin') return true;
    if (!rbacData || typeof rbacData !== 'object') return false;

    const rolePermissions = rbacData[currentUser.role] || [];
    return Array.isArray(rolePermissions) ? rolePermissions.includes(featureKey) : false;
  };

  const canManageDB = checkPermission('manage_db');
  const canManageAsset = checkPermission('manage_asset');
  const canTrainPersonalKB = checkPermission('train_kb_personal');
  const canTrainGlobalKB = checkPermission('train_kb_global');
  const canTrainSqlKB = checkPermission('train_kb_sql');
  const canTrainKB = canTrainPersonalKB || canTrainGlobalKB || canTrainSqlKB;
  const canViewKnowledgePanel = canTrainKB || canManageAsset;
  const canConfigLLM = checkPermission('config_llm');
  const canSwitchLlm = checkPermission('switch_llm');
  const canValidateKnowledge = currentUser?.role === 'admin';

  const [currentView, setCurrentView] = useState('chat');
  const [currentDb, setCurrentDb] = useState('');
  const [currentDbType, setCurrentDbType] = useState('sqlite');

  // 云端同步相关状态
  const [isCloudLoading, setIsCloudLoading] = useState(false);
  const [sessions, setSessions] = useState([{ id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() }]);
  const [activeSessionId, setActiveSessionId] = useState(sessions[0]?.id);
  const [dashboards, setDashboards] = useState([{ id: `db_${Date.now()}`, name: '全局大盘', items: [] }]);
  const [targetMsgId, setTargetMsgId] = useState(null);

  const [savedLlms, setSavedLlms] = useState([]);
  const [defaultLlmId, setDefaultLlmId] = useState('');
  const [myLlmId, setMyLlmId] = useState('');
  const [currentLlm, setCurrentLlm] = useState('');
  const [contextLen, setContextLen] = useState(4);
  const effectiveLlmId = canSwitchLlm ? (myLlmId || defaultLlmId) : defaultLlmId;

  const [availableTables, setAvailableTables] = useState([]);
  const [selectedTables, setSelectedTables] = useState([]);
  const [assetSchemaModal, setAssetSchemaModal] = useState({ open: false, name: '', ddl: '' });
  const [assetSearchText, setAssetSearchText] = useState('');
  const assetRequestRef = useRef(null);
  const [savedDataSources, setSavedDataSources] = useState([]);
  const [defaultDataSourceId, setDefaultDataSourceId] = useState('');

  const [kbData, setKbData] = useState([]);
  const [searchSqlResults, setSearchSqlResults] = useState(null);
  const [searchDocResults, setSearchDocResults] = useState(null);
  const [knowledgeValidationResult, setKnowledgeValidationResult] = useState(null);
  const [ruleText, setRuleText] = useState('');
  const [ruleScope, setRuleScope] = useState('tenant');
  const [systemUsers, setSystemUsers] = useState([]);

  // 根据权限自动选择默认规则作用域
  useEffect(() => {
    if (!canTrainPersonalKB && canTrainGlobalKB) setRuleScope('global');
    if (canTrainPersonalKB) setRuleScope('tenant');
  }, [canTrainPersonalKB, canTrainGlobalKB]);

  const [userSearchText, setUserSearchText] = useState('');
  const [editingItem, setEditingItem] = useState(null);

  const [isWelcomeModalVisible, setIsWelcomeModalVisible] = useState(false);
  const [isConfigModalVisible, setIsConfigModalVisible] = useState(false);
  const [isAssetModalVisible, setIsAssetModalVisible] = useState(false);
  const [isLlmModalVisible, setIsLlmModalVisible] = useState(false);
  const [isAddLlmModalVisible, setIsAddLlmModalVisible] = useState(false);
  const [isKBModalVisible, setIsKBModalVisible] = useState(false);
  const [isAddKBModalVisible, setIsAddKBModalVisible] = useState(false);
  const [isEditKBModalVisible, setIsEditKBModalVisible] = useState(false);

  const [isConnectingDB, setIsConnectingDB] = useState(false);
  const [isAssetLoading, setIsAssetLoading] = useState(false);
  const [isTrainingAssets, setIsTrainingAssets] = useState(false);
  const [isAssetSchemaLoading, setIsAssetSchemaLoading] = useState(false);
  const [isExportingAssets, setIsExportingAssets] = useState(false);
  const [isLoadingKB, setIsLoadingKB] = useState(false);
  const [isAddingKB, setIsAddingKB] = useState(false);
  const [isEditingKB, setIsEditingKB] = useState(false);
  const [isTrainingRule, setIsTrainingRule] = useState(false);
  const [isLoadingUsers, setIsLoadingUsers] = useState(false);
  const [validatingKnowledgeKind, setValidatingKnowledgeKind] = useState(null);

  const [loginForm] = Form.useForm();
  const [configForm] = Form.useForm();
  const [llmForm] = Form.useForm();
  const [addLlmForm] = Form.useForm();

  const [securityForm] = Form.useForm();
  const [addUserForm] = Form.useForm();
  const [addKBForm] = Form.useForm();
  const [editKBForm] = Form.useForm();
  const [showOnlySelected, setShowOnlySelected] = useState(false);
  const selectedConnectDbType = Form.useWatch('db_type', configForm) || 'mysql';

  /**
   * 从后端拉取系统全局设置并初始化 UI 状态。
   *
   * 包括：已保存的 LLM 列表、默认 LLM ID、各温度参数、
   * 上下文轮数、RBAC 策略、安全限制值。
   *
   * @returns {Array} 已保存的 LLM 列表（供调用方链式使用）
   */
  const fetchSystemSettings = async () => {
    try {
      const localUser = JSON.parse(localStorage.getItem('currentUser'));
      const tenantId = currentUser?.tenant_id || localUser?.tenant_id || 'default_tenant';

      const res = await axios.get(`${API_BASE}/api/system_settings?tenant_id=${tenantId}`);
      const llms = res.data.saved_llms || [];
      const defId = res.data.default_llm_id || '';

      setSavedLlms(llms);
      setDefaultLlmId(defId);

      llmForm.setFieldsValue({
        base_url: res.data.base_url,
        model: res.data.model,
        temperature: res.data.temperature,
        temperature_analyze: res.data.temperature_analyze || 0.2,
        temperature_suggest: res.data.temperature_suggest || 0.8,
        context_len: res.data.context_len
      });
      securityForm.setFieldsValue({
        max_limit: res.data.max_limit,
        timeout: res.data.timeout
      });

      if (res.data.rbac_policies) setRbacData(res.data.rbac_policies);
      if (res.data.context_len) setContextLen(res.data.context_len);

      const savedUser = JSON.parse(localStorage.getItem('currentUser'));
      if (savedUser) {
        const savedMyLlm = localStorage.getItem(`my_llm_${savedUser.username}`);
        if (savedMyLlm && llms.some(l => l.id === savedMyLlm)) {
          setMyLlmId(savedMyLlm);
        } else {
          setMyLlmId(defId);
        }
      }
      return llms;
    } catch(e) {
      console.error("无法拉取系统配置", e);
      return [];
    }
  };

  /**
   * 拉取已保存的数据源列表和当前默认数据源 ID。
   */
  const fetchDataSources = async () => {
    try {
      const res = await axios.get(`${API_BASE}/api/data_sources`);
      const sources = res.data.data || [];
      const selectedDefault = res.data.default_data_source_id || (sources[0]?.id || '');
      setSavedDataSources(sources);
      setDefaultDataSourceId(selectedDefault);
      return sources;
    } catch (e) {
      console.error('拉取数据源列表失败', e);
      return [];
    }
  };

  /**
   * 用户登录后的数据加载入口。
   *
   * 依次：拉取系统设置 → 获取当前 DB 状态 → 拉取数据源列表。
   * 如果 LLM 列表为空，admin 角色自动弹出 LLM 配置弹窗，
   * 非 admin 角色显示维护提示。
   */
  const loadUserData = async (userObj) => {
    try {
      const fetchedLlms = await fetchSystemSettings();
      const res = await axios.get(`${API_BASE}/api/status`);

      setCurrentDb(res.data.active_db);
      setCurrentDbType(res.data.active_db_type || 'sqlite');
      setCurrentLlm(res.data.current_llm);
      await fetchDataSources();

      if (fetchedLlms.length === 0) {
        if (userObj?.role === 'admin') {
          message.warning({ content: "检测到系统未配置大模型密钥，请先完成初始化！", key: "init_llm_warning", duration: 5});
          fetchSystemUsers();
          setIsLlmModalVisible(true);
        } else {
          message.error("系统维护中：管理员尚未配置底层 AI 节点。", 5);
        }
      }
    } catch (error) {
      console.error("获取后端状态失败", error);
      setIsWelcomeModalVisible(true);
    }
  };

  useEffect(() => {
    if (currentUser && currentUser.role !== 'platform_admin') {
      loadUserData(currentUser);
    }
  }, [currentUser?.username]);

  /**
   * 云端数据同步架构。
   *
   * 设计思路：抛弃 localStorage 本地存储，所有会话和看板数据以云端数据库为准。
   * - 初次连接数据库时从云端拉取该库的会话与看板
   * - 看板变更后延迟 1 秒防抖同步到云端
   * - 对话变更通过 syncSessionToCloud 即时同步
   * - 图表孤儿检测：当源对话被删除时，看板中的图表标记为 isOrphaned
   */

  // 1. 初次连接数据库时从云端拉取该库的会话与看板
  useEffect(() => {
    const fetchCloudData = async () => {
      if (currentUser && currentDb && currentUser.role !== 'platform_admin') {
        setIsCloudLoading(true);
        try {
          // 拉取对话记录
          const resSessions = await axios.get(`${API_BASE}/api/sessions?db_name=${encodeURIComponent(currentDb)}`);
          let loadedSessions = resSessions.data;
          if (!loadedSessions || loadedSessions.length === 0) {
            loadedSessions = [{ id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() }];
          }
          setSessions(loadedSessions);
          setActiveSessionId(loadedSessions[0]?.id);
          setCurrentView('chat');

          // 拉取看板
          const resDashboards = await axios.get(`${API_BASE}/api/dashboards?db_name=${encodeURIComponent(currentDb)}`);
          let loadedDashboards = resDashboards.data;
          if (!loadedDashboards || loadedDashboards.length === 0) {
            loadedDashboards = [{ id: `db_${Date.now()}`, name: `${currentDb.split(':')[0]} 分析大盘`, items: [] }];
          }
          setDashboards(loadedDashboards);
        } catch (e) {
          console.error("加载云端数据失败", e);
          message.error("获取云端历史记录失败");
        } finally {
          setIsCloudLoading(false);
        }
      }
    };
    fetchCloudData();
  }, [currentDb, currentUser]);

  // 2. 看板防抖同步：当看板数据发生变化时延迟 1 秒同步到云端
  useEffect(() => {
    if (isCloudLoading || dashboards.length === 0 || !currentDb || !currentUser || currentUser.role === 'platform_admin') return;

    const timer = setTimeout(() => {
      const syncPayload = dashboards.map(d => ({
        ...d,
        db_name: currentDb
      }));

      axios.post(`${API_BASE}/api/dashboards/sync?db_name=${encodeURIComponent(currentDb)}`, syncPayload)
        .catch(e => console.error("看板同步云端失败", e));
    }, 1000);
    return () => clearTimeout(timer);
  }, [dashboards, currentDb, currentUser, isCloudLoading]);

  // 3. 对话精准同步封装函数
  const syncSessionToCloud = async (sessionToSync) => {
    if (!currentDb || !currentUser || currentUser.role === 'platform_admin') return;
    try {
      await axios.post(`${API_BASE}/api/sessions/sync`, {
        id: sessionToSync.id,
        title: sessionToSync.title || '新探索',
        db_name: currentDb,
        messages: sessionToSync.messages || []
      });
    } catch(e) { console.error("同步对话失败", e); }
  };

  // 4. 图表孤儿检测：当会话列表变化时检测看板中图表引用的源是否仍存在
  useEffect(() => {
    setDashboards(prevDashboards => {
      let hasChanges = false;
      const nextDashboards = prevDashboards.map(db => {
        const updatedItems = db.items.map(item => {
          if (!item.source) return item;
          const session = sessions.find(s => s.id === item.source.sessionId);

          if (!session) {
            if (!item.isOrphaned) {
              return { ...item, isSynced: false, isOrphaned: true };
            }
            return item;
          }
          if (item.isSynced === false) return item;

          const msg = session.messages.find(m => m.id === item.source.msgId);
          if (msg && (item.chartType !== msg.chart_suggestion || item.sql !== msg.sql || JSON.stringify(item.data) !== JSON.stringify(msg.data))) {
            return { ...item, chartType: msg.chart_suggestion, sql: msg.sql, data: msg.data, isOrphaned: false };
          }
          if (item.isOrphaned) {
             return { ...item, isOrphaned: false };
          }
          return item;
        });

        if (JSON.stringify(db.items) !== JSON.stringify(updatedItems)) hasChanges = true;
        return { ...db, items: updatedItems };
      });
      return hasChanges ? nextDashboards : prevDashboards;
    });
  }, [sessions]);

  /**
   * 处理用户登录。
   *
   * 成功后将 JWT 和用户信息存入 localStorage，
   * 根据角色决定加载用户数据或显示平台管理后台。
   * 针对不同 HTTP 状态码提供差异化的错误提示。
   */
  const handleLogin = async (values) => {
    try {
      const payload = { ...values };
      if (payload.username === 'xiaofeng_admin') {
        delete payload.tenant_id;
      }

      const response = await axios.post(`${API_BASE}/api/login`, payload);
      const userObj = {
        username: response.data.username,
        role: response.data.role,
        tenant_id: response.data.tenant_id
      };

      localStorage.setItem('accessToken', response.data.access_token);
      setCurrentUser(userObj);
      localStorage.setItem('currentUser', JSON.stringify(userObj));
      message.success(`欢迎回来，${userObj.username}！`);

      if (userObj.role !== 'platform_admin') {
        loadUserData(userObj);
      }
    } catch (error) {
      const statusCode = error.response?.status;
      const detail = error.response?.data?.detail || "登录失败，请稍后重试";

      let title = "登录失败";
      let content = detail;

      if (statusCode === 401) {
        title = "账号或密码错误";
        content = "用户名或密码不正确，请重新输入";
      } else if (statusCode === 400) {
        title = "信息不完整";
        content = detail;
      } else if (statusCode === 403) {
        title = "登录被拒绝";
        content = detail;
      }

      Modal.error({
        title: title,
        content: content,
        okText: "关闭"
      });
    }
  };

  /**
   * 退出登录——清除本地状态和 localStorage。
   */
  const handleLogout = () => {
    setCurrentUser(null);
    localStorage.removeItem('currentUser');
    localStorage.removeItem('accessToken');
    message.info("已退出登录");
  };

  /**
   * 拉取当前租户下所有用户的列表。
   */
  const fetchSystemUsers = async () => {
    setIsLoadingUsers(true);
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      const res = await axios.get(`${API_BASE}/api/users?tenant_id=${tenantId}`);
      setSystemUsers(res.data);
    } catch { message.error("拉取系统用户失败"); }
    finally { setIsLoadingUsers(false); }
  };

  /**
   * 修改用户角色并刷新用户列表。
   */
  const handleRoleChange = async (username, newRole) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      await axios.put(`${API_BASE}/api/users/${username}/role`, {
        role: newRole,
        tenant_id: tenantId
      });
      message.success(`成功更新权限角色`);
      fetchSystemUsers();
    } catch (error) { message.error(error.response?.data?.detail || "更新失败"); }
  };

  /**
   * 添加新用户到当前租户。
   */
  const handleAddUser = async (values) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      await axios.post(`${API_BASE}/api/users`, {
        ...values,
        tenant_id: tenantId
      });
      message.success(`成功创建用户`);
      addUserForm.resetFields();
      fetchSystemUsers();
    } catch (error) { message.error(error.response?.data?.detail || "创建失败"); }
  };

  /**
   * 删除指定用户（通过 (username, tenant_id) 复合主键定位）。
   */
  const handleDeleteUser = async (targetUsername) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      await axios.delete(`${API_BASE}/api/users/${targetUsername}?tenant_id=${tenantId}`);
      message.success(`用户已被删除`);
      fetchSystemUsers();
    } catch (error) { message.error(`删除失败: ${error.response?.data?.detail || error.message}`); }
  };

  /**
   * 保存系统全局设置。
   *
   * 空字符串的 API Key / Base URL / Model 不会发送（保留后端已有值）。
   */
  const handleSaveSettings = async (values) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      const payload = { ...values, tenant_id: tenantId };

      if (!payload.api_key) delete payload.api_key;
      if (!payload.base_url) delete payload.base_url;
      if (!payload.model) delete payload.model;
      payload.rbac_policies = rbacData;

      const res = await axios.post(`${API_BASE}/api/system_settings`, payload);
      message.success("系统全局设置已保存生效！");
      if (res.data.current_llm) setCurrentLlm(res.data.current_llm);
      if (payload.context_len) setContextLen(payload.context_len);
    } catch (error) {
      message.error(`保存失败: ${error.response?.data?.detail || error.message}`);
    }
  };

  /**
   * 用户级 LLM 切换——仅影响当前用户，存储到 localStorage。
   */
  const handleUserSwitchLlm = (newLlmId) => {
    setMyLlmId(newLlmId);
    localStorage.setItem(`my_llm_${currentUser.username}`, newLlmId);
    const modelName = savedLlms.find(l => l.id === newLlmId)?.name;
    message.success(`已切换至分析基座: ${modelName}`);
  };

  /**
   * 设定全局默认 LLM（影响所有用户）。
   */
  const handleSetDefaultLlm = async (targetId) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      await axios.post(`${API_BASE}/api/system_settings`, {
        default_llm_id: targetId,
        tenant_id: tenantId
      });
      setDefaultLlmId(targetId);
      message.success("已更新全局默认模型");
    } catch { message.error("设置失败"); }
  };

  /**
   * 新增 LLM 配置节点到 AI 引擎池。
   *
   * 如果是首个 LLM，自动设为默认。
   */
  const handleAddLlm = async (values) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      const newLlm = { id: `llm_${Date.now()}`, ...values };
      const updatedLlms = [...savedLlms, newLlm];
      const newDefId = updatedLlms.length === 1 ? newLlm.id : defaultLlmId;

      await axios.post(`${API_BASE}/api/system_settings`, {
        saved_llms: updatedLlms,
        default_llm_id: newDefId,
        tenant_id: tenantId
      });

      setSavedLlms(updatedLlms);
      setDefaultLlmId(newDefId);
      message.success(`模型入库成功`);
      setIsAddLlmModalVisible(false);
      addLlmForm.resetFields();
    } catch { message.error(`添加失败`); }
  };

  /**
   * 从 AI 引擎池中删除指定 LLM 配置。
   */
  const handleDeleteLlm = async (targetId) => {
    try {
      const tenantId = currentUser?.tenant_id || 'default_tenant';
      const updatedLlms = savedLlms.filter(llm => llm.id !== targetId);
      await axios.post(`${API_BASE}/api/system_settings`, {
        saved_llms: updatedLlms,
        tenant_id: tenantId
      });
      setSavedLlms(updatedLlms);
      message.success("模型已安全移除");
    } catch { message.error("删除失败"); }
  };

  /**
   * RBAC 权限变更处理——含关联权限自动联动逻辑。
   *
   * 联动规则：
   * - 开启 edit_sql 时自动开启 view_sql（能改 SQL 必须先能看 SQL）
   * - 关闭 view_sql 时自动关闭 edit_sql
   */
  const handleRbacChange = (role, featureKey, isChecked) => {
    setRbacData(prev => {
      let roleKeys = prev[role] ? [...prev[role]] : [];
      if (isChecked) {
        if (!roleKeys.includes(featureKey)) roleKeys.push(featureKey);
        if (featureKey === 'edit_sql' && !roleKeys.includes('view_sql')) {
          roleKeys.push('view_sql');
          message.info(`已自动为 ${role} 开启关联权限：允许查看 SQL`);
        }
      } else {
        roleKeys = roleKeys.filter(k => k !== featureKey);
        if (featureKey === 'view_sql' && roleKeys.includes('edit_sql')) {
          roleKeys = roleKeys.filter(k => k !== 'edit_sql');
          message.warning(`已自动为 ${role} 关闭关联权限：允许修改 SQL`);
        }
      }
      return { ...prev, [role]: roleKeys };
    });
  };

  /**
   * 打开远程数据库连接配置弹窗。
   */
  const openRemoteConnection = () => {
    setIsWelcomeModalVisible(false);
    fetchDataSources();
    setIsConfigModalVisible(true);
  };

  /**
   * 数据库类型切换时自动填充默认端口。
   *
   * MySQL=3306, PostgreSQL=5432, SQLServer=1433, ClickHouse=8123。
   * SQLite/CSV 文件模式清空连接字段。
   */
  const handleDbTypeChange = (dbType) => {
    if (dbType === 'mysql') {
      configForm.setFieldsValue({ port: 3306 });
    } else if (dbType === 'postgresql') {
      configForm.setFieldsValue({ port: 5432 });
    } else if (dbType === 'sqlserver') {
      configForm.setFieldsValue({ port: 1433 });
    } else if (dbType === 'clickhouse') {
      configForm.setFieldsValue({ port: 8123 });
    } else if (dbType === 'sqlite_file') {
      configForm.setFieldsValue({
        host: '', port: undefined, username: '', password: '', database: '', sqlite_path: ''
      });
    } else if (dbType === 'csv_file') {
      configForm.setFieldsValue({
        host: '', port: undefined, username: '', password: '', database: '', sqlite_path: '', csv_path: '', csv_table_name: ''
      });
    }
  };

  /**
   * 将已保存数据源的配置填充到连接表单。
   */
  const handleFillSourceToForm = (sourceId) => {
    const source = savedDataSources.find(s => s.id === sourceId);
    if (!source) return;
    configForm.setFieldsValue({
      db_type: source.db_type, host: source.host, port: source.port, username: source.username,
      database: source.database, sqlite_path: source.sqlite_path, csv_path: source.csv_path,
      csv_table_name: source.csv_table_name, source_name: source.name, save_source: true
    });
    message.info(`已将数据源 [${source.name}] 填充到连接表单`);
  };

  /**
   * 切换到指定已保存的数据源。
   *
   * 切换成功后：清空知识库缓存 → 更新当前 DB 状态 →
   * 如果是新数据源且用户有资产挂载权限且表未训练，则弹出挂载建议。
   */
  const handleSwitchDataSource = async (sourceId) => {
    if (!sourceId) return;
    setIsConnectingDB(true);
    try {
      const res = await axios.post(`${API_BASE}/api/data_sources/switch`, { source_id: sourceId });
      setCurrentDb(res.data.active_db);
      setDefaultDataSourceId(sourceId);

      setKbData([]);
      setSearchSqlResults(null);
      setSearchDocResults(null);

      const switchedSource = savedDataSources.find(s => s.id === sourceId);
      if (switchedSource) setCurrentDbType(switchedSource.db_type);

      message.success(res.data.message || '数据源切换成功');
      setIsConfigModalVisible(false);

      setTimeout(async () => {
        if (canManageAsset && !res.data.active_db.includes('示例')) {
          try {
            const tableRes = await axios.get(`${API_BASE}/api/tables`);
            if (tableRes.data.trained_tables && tableRes.data.trained_tables.length === 0) {
              Modal.confirm({
                title: '发现新数据源',
                content: '当前数据库尚未在【数据资产管家】中挂载核心表，AI 无法精准分析。是否立即挂载以生成推荐问题？',
                okText: '立即挂载',
                cancelText: '稍后再说',
                onOk: () => {
                  setAssetSearchText('');
                  setShowOnlySelected(false);
                  setIsAssetModalVisible(true);
                  setAvailableTables(tableRes.data.tables || []);
                  setSelectedTables([]);
                }
              });
            }
          } catch { /* 资产引导失败不影响数据源切换 */ }
        }
      }, 800);

    } catch (error) {
      message.error(error.response?.data?.detail || '切换数据源失败');
    } finally {
      setIsConnectingDB(false);
    }
  };

  /**
   * 删除已保存的数据源配置。
   *
   * 删除后自动刷新数据源列表，如果当前使用的数据源被删除则后端返回新的活跃源。
   */
  const handleDeleteDataSource = async (sourceId) => {
    if (!sourceId) return;
    setIsConnectingDB(true);
    try {
      const res = await axios.delete(`${API_BASE}/api/data_sources/${sourceId}`);
      await fetchDataSources();

      if (res.data?.active_db !== undefined) {
        setCurrentDb(res.data.active_db || '');
      }
      if (res.data?.active_db_type !== undefined) {
        setCurrentDbType(res.data.active_db_type || 'sqlite');
      }

      message.success(res.data?.message || '数据源已删除');
    } catch (error) {
      Modal.error({
        title: '删除失败',
        content: error.response?.data?.detail || error.message || '删除数据源失败',
        okText: '关闭'
      });
    } finally {
      setIsConnectingDB(false);
    }
  };

  /**
   * 连接远程数据库并保存配置。
   *
   * 根据 db_type 自动格式化显示名称（SQLite 显示文件名、CSV 显示文件名、远程显示 db_type:database）。
   * 连接成功且为新数据源时自动提示资产挂载。
   */
  const handleConnectRealDB = async (values) => {
    setIsConnectingDB(true);
    try {
      const url = `${API_BASE}/api/connect_db`;
      await axios.post(url, values);
      const newDbNameStr = values.db_type === 'sqlite_file'
        ? `sqlite: ${(values.sqlite_path || '').split('/').pop() || 'local.db'}`
        : values.db_type === 'csv_file'
          ? `csv: ${(values.csv_path || '').split('/').pop() || 'data.csv'}`
          : `${values.db_type}: ${values.database}`;
      setCurrentDb(newDbNameStr);
      setCurrentDbType(values.db_type === 'sqlite_file' ? 'sqlite' : values.db_type === 'csv_file' ? 'csv' : values.db_type);

      setKbData([]);
      setSearchSqlResults(null);

      await fetchDataSources();

      await fetchDataSources();
      message.success(
        values.db_type === 'sqlite_file'
          ? `已连接 SQLite 文件 [${(values.sqlite_path || '').split('/').pop() || ''}]`
          : values.db_type === 'csv_file'
            ? `已连接 CSV 数据源 [${(values.csv_path || '').split('/').pop() || ''}]`
            : `已连接到远程数据库 [${values.database}]`
      );
      setIsConfigModalVisible(false);

      setTimeout(async () => {
        if (canManageAsset && !newDbNameStr.includes('示例')) {
          try {
            const tableRes = await axios.get(`${API_BASE}/api/tables`);
            if (tableRes.data.trained_tables && tableRes.data.trained_tables.length === 0) {
              setAssetSearchText('');
              setIsAssetModalVisible(true);
              setAvailableTables(tableRes.data.tables || []);
              setSelectedTables([]);
              message.info({ content: "这是一个全新数据库！请勾选核心表同步，以便 AI 精准分析并生成推荐问题！", duration: 6 });
            }
          } catch { /* 资产引导失败不影响数据源连接 */ }
        }
      }, 800);
    } catch (error) {
      message.error(error.response?.data?.detail || `配置失败`);
    }
    finally { setIsConnectingDB(false); }
  };

  /**
   * 一键切换到内置示例音乐库（Chinook SQLite 数据库）。
   */
  const handleSwitchToSampleDB = async () => {
    setIsConnectingDB(true);
    try {
      await axios.post(`${API_BASE}/api/connect_sample_db`);
      setCurrentDb("示例音乐库 (Chinook)");
      setCurrentDbType('sqlite');
      await fetchDataSources();
      message.success("已切回示例数据库");
      setIsConfigModalVisible(false);
      setIsWelcomeModalVisible(false);
    } catch (error) {
      message.error(`切换失败: ${error.response?.data?.detail || error.message}`);
    }
    finally { setIsConnectingDB(false); }
  };

  /**
   * 打开数据资产管家——拉取可用表列表和已训练表列表。
   *
   * 使用 requestId 机制防止快速切换数据源时的竞态条件。
   */
  const openAssetManager = async (targetDbName = null) => {
    const dbToCheck = (targetDbName && typeof targetDbName === 'string') ? targetDbName : currentDb;
    if (!dbToCheck || dbToCheck.includes('示例')) return message.warning("请先连接真实业务数据库！");

    setAssetSearchText('');
    setIsAssetModalVisible(true);
    setIsAssetLoading(true);
    setAvailableTables([]);
    setSelectedTables([]);

    const currentRequestId = `${dbToCheck}_${Date.now()}`;
    assetRequestRef.current = currentRequestId;

    try {
      const res = await axios.get(`${API_BASE}/api/tables`);
      if (assetRequestRef.current !== currentRequestId) return;

      setAvailableTables(res.data.tables);
      if (res.data.trained_tables) setSelectedTables(res.data.trained_tables);
    } catch {
      if (assetRequestRef.current === currentRequestId) message.error("拉取数据库表结构失败");
    } finally {
      if (assetRequestRef.current === currentRequestId) setIsAssetLoading(false);
    }
  };

  /**
   * 将选中的表结构同步给 AI 知识库。
   *
   * 训练完成后触发推荐问题的异步刷新。
   */
  const handleTrainTables = async () => {
    setIsTrainingAssets(true);
    try {
      await axios.post(`${API_BASE}/api/train_tables`, { tables: selectedTables });
      setIsTrainingAssets(false);
      setIsAssetModalVisible(false);

      message.loading({ content: '资产挂载成功！AI 正在为您阅读表结构并生成专属推荐问题，请稍候...', key: 'refreshSugg', duration: 0 });
      try {
        await axios.post(`${API_BASE}/api/refresh_suggestions`, {});
        message.success({ content: '推荐问题更新成功', key: 'refreshSugg', duration: 3 });
      } catch {
        message.error({ content: '自动更新失败，请稍后重试', key: 'refreshSugg', duration: 4 });
      }
    } catch {
      setIsTrainingAssets(false);
      message.error(`同步失败`);
    }
  };

  const fetchAssetSchemas = async (tables) => {
    const res = await axios.post(`${API_BASE}/api/table_schemas`, { tables });
    return res.data.schemas || [];
  };

  const handleViewAssetSchema = async (record) => {
    setAssetSchemaModal({ open: true, name: record.name, ddl: '' });
    setIsAssetSchemaLoading(true);
    try {
      const schemas = await fetchAssetSchemas([record.name]);
      setAssetSchemaModal({ open: true, name: record.name, ddl: schemas[0]?.ddl || '未读取到结构定义' });
    } catch (error) {
      message.error(error.response?.data?.detail || '读取表结构失败');
      setAssetSchemaModal({ open: false, name: '', ddl: '' });
    } finally {
      setIsAssetSchemaLoading(false);
    }
  };

  const handleExportSelectedAssets = async () => {
    if (!selectedTables.length) return message.warning('请先勾选需要导出的数据资产');

    setIsExportingAssets(true);
    try {
      const schemas = await fetchAssetSchemas(selectedTables);
      const content = schemas
        .map(item => `-- ${item.name}\n${item.ddl || '-- 未读取到结构定义'}`)
        .join('\n\n');
      const blob = new Blob([content], { type: 'text/sql;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `data_asset_schemas_${Date.now()}.sql`;
      link.click();
      URL.revokeObjectURL(url);
      message.success(`已导出 ${schemas.length} 个数据资产结构`);
    } catch (error) {
      message.error(error.response?.data?.detail || '导出失败');
    } finally {
      setIsExportingAssets(false);
    }
  };

  /**
   * 拉取知识库全部训练数据；资产管理员额外拉取 DDL 表结构记忆。
   */
  const fetchKBData = async () => {
    setIsLoadingKB(true);
    try {
      const includeSchema = canManageAsset ? '&include_schema=true' : '';
      const response = await axios.get(`${API_BASE}/api/training?t=${Date.now()}${includeSchema}`);
      setKbData(response.data);
    } catch { message.error(`获取失败`); }
    finally { setIsLoadingKB(false); }
  };

  /**
   * 录入业务规则文档到 AI 知识库。
   */
  const handleAddBusinessRule = async () => {
    if (!ruleText.trim()) return message.warning("请输入业务规则");
    setIsTrainingRule(true);
    try {
      await axios.post(`${API_BASE}/api/train_doc`, {
        content: ruleText,
        username: currentUser.username,
        scope: ruleScope,
        tenant_id: currentUser.tenant_id
      });
      message.success("录入成功");
      setRuleText('');
      fetchKBData();
    } catch { message.error(`录入失败`); }
    finally { setIsTrainingRule(false); }
  };

  /**
   * 语义检索知识库中的 SQL 问答对。
   */
  const handleSearchKB = async (value) => {
    if (!value.trim()) { setSearchSqlResults(null); return; }
    setIsLoadingKB(true);
    try {
      const res = await axios.get(`${API_BASE}/api/search_kb?q=${encodeURIComponent(value)}`);
      setSearchSqlResults(res.data.data);
      if (res.data.data.length === 0) message.info("暂无相似经验");
    } catch { message.error("检索失败"); }
    finally { setIsLoadingKB(false); }
  };

  /**
   * 语义检索知识库中的业务规则文档。
   */
  const handleSearchDoc = async (value) => {
    if (!value.trim()) { setSearchDocResults(null); return; }
    setIsLoadingKB(true);
    try {
      const res = await axios.get(`${API_BASE}/api/search_doc?q=${encodeURIComponent(value)}`);
      setSearchDocResults(res.data.data);
      if (res.data.data.length === 0) message.info("暂无相似业务规则");
    } catch {
      message.error("检索失败");
    } finally {
      setIsLoadingKB(false);
    }
  };

  /**
   * 手动添加问答对到知识库。
   */
  const handleAddKBSubmit = async () => {
    try {
      const values = await addKBForm.validateFields();
      setIsAddingKB(true);
      await axios.post(`${API_BASE}/api/training`, {
        question: values.question,
        sql: values.sql,
        tenant_id: currentUser.tenant_id });
      message.success("添加成功");
      setIsAddKBModalVisible(false); addKBForm.resetFields(); fetchKBData();
    } catch { message.error(`添加失败`); }
    finally { setIsAddingKB(false); }
  };

  /**
   * 打开知识库条目的编辑弹窗，根据类型（doc/sql）预填表单。
   */
  const handleOpenEditKB = (record, type) => {
    setEditingItem({ ...record, type });
    if (type === 'doc') {
      editKBForm.setFieldsValue({ content: record.content });
    }
    else editKBForm.setFieldsValue({ question: record.question, sql: record.content });
    setIsEditKBModalVisible(true);
  };

  /**
   * 提交知识库条目的编辑——先删除旧条目再创建新条目（避免 ChromaDB 的原地更新兼容问题）。
   *
   * 对于文档类型：保留原有的作用域标记（[GLOBAL] / [TENANT:xxx] / [USER:xxx]），
   * 清除用户输入中可能混入的前缀后重新添加。
   */
  const handleEditKBSubmit = async () => {
    try {
      const values = await editKBForm.validateFields();
      setIsEditingKB(true);
      await axios.delete(`${API_BASE}/api/training/${editingItem.id}`);
      if (editingItem.type === 'doc') {
        const isGlobal = (editingItem.content || '').startsWith('[GLOBAL]');
        const cleanContent = values.content.replace(/^\[(?:GLOBAL|USER:[^\]]+|TENANT:[^\]]+)\]\s*/i, '');

        await axios.post(`${API_BASE}/api/train_doc`, {
          content: cleanContent,
          username: currentUser.username,
          scope: isGlobal ? 'global' : 'tenant',
          tenant_id: currentUser.tenant_id
        });
      } else {
        await axios.post(`${API_BASE}/api/training`, {
          question: values.question,
          sql: values.sql,
          tenant_id: currentUser.tenant_id });
      }
      message.success("修改成功");
      setIsEditKBModalVisible(false);
      setSearchDocResults(null);
      setSearchSqlResults(null);
      fetchKBData();
    } catch { message.error(`修改失败`); }
    finally { setIsEditingKB(false); }
  };

  /**
   * 从知识库中删除指定条目。
   */
  const handleDeleteKBItem = async (id) => {
    try {
      await axios.delete(`${API_BASE}/api/training/${id}`);
      setSearchDocResults(null);
      setSearchSqlResults(null);
      fetchKBData();
    }
    catch { message.error(`移除失败`); }
  };

  const handleValidateKnowledge = async (kind) => {
    setValidatingKnowledgeKind(kind);
    try {
      const res = await axios.post(`${API_BASE}/api/knowledge/validate`, { kind });
      setKnowledgeValidationResult(res.data);
      const issueCount = (res.data.items || []).reduce((sum, item) => sum + (item.issues?.length || 0), 0);
      message.success(issueCount ? `校验完成，发现 ${issueCount} 个待关注点` : '校验完成，未发现明显问题');
    } catch (error) {
      message.error(error.response?.data?.detail || '知识库校验失败');
    } finally {
      setValidatingKnowledgeKind(null);
    }
  };

  const downloadKnowledgeValidationFile = (content, mimeType, extension) => {
    if (!knowledgeValidationResult) return;
    const blob = new Blob([content], { type: `${mimeType};charset=utf-8` });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `knowledge_validation_${knowledgeValidationResult.record_id || Date.now()}.${extension}`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const escapeExportText = (value) => String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

  const flattenValidationIssues = (item) => (item.issues || []).map(issue =>
    `[${issue.severity || '-'} / ${issue.category || '-'}] ${issue.message || ''}${issue.suggestion ? ` 建议：${issue.suggestion}` : ''}`
  ).join('\n');

  const handleExportKnowledgeValidationWord = () => {
    if (!knowledgeValidationResult) return;
    const title = knowledgeValidationResult.kind === 'docs' ? '业务规则与术语自动校验结果' : '标准 SQL 经验库自动校验结果';
    const rows = (knowledgeValidationResult.items || []).map(item => `
      <tr>
        <td>${escapeExportText(item.status)}</td>
        <td>${escapeExportText(knowledgeValidationResult.kind === 'docs' ? item.content : `${item.question || '-'}\n\n${item.sql || ''}`).replace(/\n/g, '<br>')}</td>
        <td>${escapeExportText(item.summary || '')}<br>结构 ${item.related_ddl_count || 0}<br>${escapeExportText((item.related_assets || []).join(', '))}</td>
        <td>${escapeExportText(flattenValidationIssues(item) || '未发现明显问题').replace(/\n/g, '<br>')}</td>
      </tr>
    `).join('');
    const html = `
      <html>
        <head><meta charset="utf-8"><style>body{font-family:Arial,"Microsoft YaHei",sans-serif;}table{border-collapse:collapse;width:100%;}th,td{border:1px solid #999;padding:8px;vertical-align:top;}th{background:#f2f2f2;}pre{white-space:pre-wrap;}</style></head>
        <body>
          <h2>${title}</h2>
          <p>记录：${escapeExportText(knowledgeValidationResult.record_id || '-')}</p>
          <p>时间：${escapeExportText(knowledgeValidationResult.created_at || '-')}；方言：${escapeExportText(knowledgeValidationResult.dialect || '-')}；数据源：${escapeExportText(knowledgeValidationResult.active_db || '-')}</p>
          <p>校验条数：${knowledgeValidationResult.items?.length || 0}；问题数：${knowledgeValidationResult.issue_count ?? 0}</p>
          <table><thead><tr><th>状态</th><th>知识条目</th><th>校验摘要</th><th>问题与建议</th></tr></thead><tbody>${rows}</tbody></table>
        </body>
      </html>
    `;
    downloadKnowledgeValidationFile(html, 'application/msword', 'doc');
    message.success('校验结果已导出为 Word');
  };

  const handleExportKnowledgeValidationCsv = () => {
    if (!knowledgeValidationResult) return;
    const csvEscape = (value) => `"${String(value ?? '').replace(/"/g, '""')}"`;
    const rows = [
      ['记录ID', '类型', '创建时间', '数据源方言', '数据源', '状态', '知识条目', '校验摘要', '相关资产', '问题与建议'],
      ...(knowledgeValidationResult.items || []).map(item => [
        knowledgeValidationResult.record_id || '',
        knowledgeValidationResult.kind === 'docs' ? '业务规则与术语' : '标准 SQL 经验库',
        knowledgeValidationResult.created_at || '',
        knowledgeValidationResult.dialect || '',
        knowledgeValidationResult.active_db || '',
        item.status || '',
        knowledgeValidationResult.kind === 'docs' ? item.content : `${item.question || ''}\n${item.sql || ''}`,
        item.summary || '',
        (item.related_assets || []).join(', '),
        flattenValidationIssues(item) || '未发现明显问题',
      ]),
    ];
    const csv = `\ufeff${rows.map(row => row.map(csvEscape).join(',')).join('\n')}`;
    downloadKnowledgeValidationFile(csv, 'text/csv', 'csv');
    message.success('校验结果已导出');
  };

  // =========================================================================
  // 会话管理（云端联动版）
  // =========================================================================

  /**
   * 新建空白对话——如已存在空对话则不重复创建，直接切换到该会话。
   */
  const handleNewChat = () => {
    const existingEmptySession = sessions.find(s => s.messages && s.messages.length === 0);
    if (existingEmptySession) {
      message.warning("当前已是全新的探索窗口！");
      setActiveSessionId(existingEmptySession.id);
      setCurrentView('chat');
      return;
    }
    const newSession = { id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() };
    setSessions([newSession, ...sessions]);
    setActiveSessionId(newSession.id);
    setCurrentView('chat');
    syncSessionToCloud(newSession);
  };

  /**
   * 更新当前活跃会话的消息列表——同时自动生成标题（取第一条系统消息的 title）并同步云端。
   */
  const updateActiveSession = (messagesOrUpdater) => {
    setSessions(prev => prev.map(s => {
      if (s.id === activeSessionId) {
        const previousMessages = Array.isArray(s.messages) ? s.messages : [];
        const resolvedMessages = typeof messagesOrUpdater === 'function'
          ? messagesOrUpdater(previousMessages)
          : messagesOrUpdater;
        const newMessages = Array.isArray(resolvedMessages) ? resolvedMessages : previousMessages;
        let newTitle = s.title;
        if ((s.title === '新对话' || s.title === '新探索') && newMessages.length >= 2) {
          const firstSys = newMessages.find(m => m.role === 'system' && m.title);
          if (firstSys) newTitle = firstSys.title;
        }
        const updatedSession = { ...s, messages: newMessages, title: newTitle, timestamp: Date.now() };
        syncSessionToCloud(updatedSession);
        return updatedSession;
      }
      return s;
    }));
  };

  /**
   * 跳转到指定会话的指定消息位置（从看板双击图表触发）。
   */
  const handleJumpToChat = (sessionId, msgId) => {
    setCurrentView('chat');
    setActiveSessionId(sessionId);
    setTargetMsgId(msgId);
  };

  /**
   * 清空当前数据源下的所有会话——云端删除 + 本地重建空会话。
   */
  const handleClearAllSessions = () => {
    Modal.confirm({
      title: '确认清空？',
      content: '这将在云端永久删除当前数据源的所有对话记录！',
      okType: 'danger',
      onOk: () => {
        sessions.forEach(s => {
          axios.delete(`${API_BASE}/api/sessions/${s.id}`).catch(()=>{});
        });
        const newSession = { id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() };
        setSessions([newSession]);
        setActiveSessionId(newSession.id);
        setCurrentView('chat');
        syncSessionToCloud(newSession);
      }
    });
  };

  /**
   * 删除指定会话——云端删除 + 若为最后一个则自动创建新空会话。
   */
  const handleDeleteSession = (sessionId) => {
    Modal.confirm({
      title: '确认删除？',
      onOk: async () => {
        try { await axios.delete(`${API_BASE}/api/sessions/${sessionId}`); } catch { /* 本地会话仍需移除 */ }
        const newSessions = sessions.filter(s => s.id !== sessionId);
        if (newSessions.length === 0) {
          const newS = { id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() };
          newSessions.push(newS);
          syncSessionToCloud(newS);
        }
        setSessions(newSessions);
        if (activeSessionId === sessionId) setActiveSessionId(newSessions[0].id);
      }
    });
  };

  /**
   * 重命名会话——通过 Modal 内嵌 Input 收集新名称。
   */
  const handleRenameSession = (session) => {
    let newName = session.title;
    Modal.confirm({
      title: '重命名',
      content: <Input defaultValue={session.title} onChange={e => newName = e.target.value} />,
      onOk: () => {
        if (newName.trim()) {
          setSessions(prev => prev.map(s => {
            if (s.id === session.id) {
              const updated = { ...s, title: newName.trim() };
              syncSessionToCloud(updated);
              return updated;
            }
            return s;
          }));
        }
      }
    });
  };

  const handleTogglePinSession = (sessionId) => { setSessions(prev => prev.map(s => s.id === sessionId ? { ...s, isPinned: !s.isPinned } : s)); };
  const handleOpenKBModal = () => { setIsKBModalVisible(true); fetchKBData(); };

  /**
   * 复活已变成孤儿的图表——创建新会话并注入图表对应的 SQL 和数据。
   *
   * 当源对话被删除后，看板中的图表标记为 isOrphaned。
   * 此函数创建新对话并将图表的 SQL 和数据作为系统消息注入，
   * 用户可以基于恢复的数据继续追问。
   */
  const handleResurrectWidget = (widget) => {
    const newSessionId = `session_${Date.now()}`;
    const newMsgId = Date.now() + 1;

    const snapCacheKey = `widget_${widget.id}`;
    const syncCacheKey = `msg_${newMsgId}`;
    if (window.__CHART_ZOOM_CACHE__?.[snapCacheKey]) {
      if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};
      window.__CHART_ZOOM_CACHE__[syncCacheKey] = { ...window.__CHART_ZOOM_CACHE__[snapCacheKey] };
    }

    const questionText = widget.originalQuestion || widget.title || "请分析图表数据";

    const newSession = {
      id: newSessionId,
      title: `[恢复] ${widget.title}`,
      timestamp: Date.now(),
      messages: [
        { id: Date.now(), role: 'user', content: questionText },
        {
          id: newMsgId, role: 'system', title: "数据复活成功",
          message: "已恢复该图表的数据和底层 SQL。您可以继续追问。",
          sql: widget.sql,
          data: widget.data,
          chart_suggestion: widget.chartType,
          actual_model: currentLlm
        }
      ]
    };
    setSessions([newSession, ...sessions]);
    syncSessionToCloud(newSession);

    setDashboards(prev => prev.map(db => ({
      ...db,
      items: db.items.map(item => item.id === widget.id
        ? { ...item, isOrphaned: false, isSynced: true, source: { sessionId: newSessionId, msgId: newMsgId } }
        : item)
    })));

    setActiveSessionId(newSessionId);
    setTargetMsgId(newMsgId);
    setCurrentView('chat');
    message.success("图表已成功复活！");
  };

  /**
   * 构建左侧会话列表的分组菜单项。
   *
   * 分组规则：置顶 > 今天 > 最近 7 天 > 更早。
   * 每个会话项包含右键菜单（置顶/重命名/删除）。
   */
  const getGroupedMenuItems = () => {
    const now = Date.now(); const pinned = []; const today = []; const recent = []; const older = [];
    const sortedSessions = [...sessions].sort((a, b) => {
      const timeA = a.timestamp || 0;
      const timeB = b.timestamp || 0;
      return timeB - timeA;
    });

    sortedSessions.forEach(s => {
      const diffDays = (now - (s.timestamp || now)) / (1000 * 3600 * 24);
      const sessionMenu = { items: [ { key: 'pin', icon: <PushpinOutlined />, label: s.isPinned ? '取消置顶' : '置顶', onClick: (e) => { e.domEvent.stopPropagation(); handleTogglePinSession(s.id); } }, { type: 'divider' }, { key: 'rename', icon: <EditOutlined />, label: '重命名', onClick: (e) => { e.domEvent.stopPropagation(); handleRenameSession(s); } }, { key: 'delete', icon: <DeleteOutlined />, label: '删除', danger: true, onClick: (e) => { e.domEvent.stopPropagation(); handleDeleteSession(s.id); } } ] };
      const menuItem = {
        key: s.id,
        label: (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
            <div style={{ display: 'flex', alignItems: 'center', overflow: 'hidden' }}>
              {s.isPinned ? <PushpinOutlined style={{ marginRight: 8, flexShrink: 0, color: '#fa8c16' }} /> : <MessageOutlined style={{ marginRight: 8, flexShrink: 0 }} />}
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '110px' }}>{s.title}</span>
            </div>
            <Dropdown menu={sessionMenu} trigger={['click']}>
              <div onClick={e => e.stopPropagation()} style={{ padding: '0 4px', color: '#888' }}><MoreOutlined /></div>
            </Dropdown>
          </div>
        ),
      };
      if (s.isPinned) pinned.push(menuItem); else if (diffDays < 1) today.push(menuItem); else if (diffDays <= 7) recent.push(menuItem); else older.push(menuItem);
    });

    const items = [];
    if (pinned.length > 0) items.push({ type: 'group', label: '置顶', children: pinned });
    if (today.length > 0) items.push({ type: 'group', label: '今天', children: today });
    if (recent.length > 0) items.push({ type: 'group', label: '最近 7 天', children: recent });
    if (older.length > 0) items.push({ type: 'group', label: '更早', children: older });
    return items;
  };

  /**
   * 过滤知识库数据中的 SQL 问答对。
   */
  const sqlKnowledge = kbData.filter(item => item.training_data_type === 'sql' || item.question);
  const schemaKnowledge = kbData.filter(item => item.training_data_type === 'ddl' || String(item.content || '').trim().toUpperCase().startsWith('CREATE '));
  /**
   * 过滤知识库数据中的业务规则文档。
   *
   * 权限过滤逻辑：
   * - [GLOBAL] 标记的规则所有人可见
   * - [TENANT:currentTenant] 标记的规则同企业用户可见
   * - [USER:currentUser] 标记的旧规则仅本人可见
   * - 无前缀标记的旧数据（向后兼容）所有人可见
   * - 其他企业或其他用户的专属规则不显示
   */
  const docKnowledge = kbData.filter(item => {
    const contentStr = (item.content || '').trim().toUpperCase();
    if (contentStr.startsWith('CREATE ')) return false;
    const isDoc = item.training_data_type === 'documentation' || (!item.question && item.content);
    if (!isDoc) return false;

    const currentUserName = currentUser?.username?.toUpperCase();
    const currentTenantId = currentUser?.tenant_id?.toUpperCase();
    if (contentStr.startsWith('[GLOBAL]')) return true;
    if (currentTenantId && contentStr.startsWith(`[TENANT:${currentTenantId}]`)) return true;
    if (contentStr.startsWith(`[USER:${currentUserName}]`)) return true;
    if (!contentStr.startsWith('[USER:') && !contentStr.startsWith('[TENANT:')) return true;
    return false;
  });

  const menuItemStyle = { padding: '12px 20px', fontSize: '15px' };
  const userMenuItems = [
    { key: 'role', disabled: true, style: menuItemStyle, label: <div style={{ color: '#888', padding: '4px 0' }}>当前角色: <strong style={{color: '#333'}}>{currentUser?.role}</strong></div> },
    { type: 'divider' },
    ...(canManageAsset ? [{ key: 'asset', style: menuItemStyle, icon: <AppstoreAddOutlined style={{ color: '#1677ff', fontSize: '16px' }}/>, label: '数据资产管家', onClick: openAssetManager }] : []),
    ...(canManageDB ? [{ key: 'db', style: menuItemStyle, icon: <ApiOutlined style={{ color: '#52c41a', fontSize: '16px' }}/>, label: currentDb ? '切换连接数据库' : '连接远程数据库', onClick: openRemoteConnection }] : []),
    ...(canViewKnowledgePanel ? [{ key: 'kb', style: menuItemStyle, icon: <BookOutlined style={{ color: '#722ed1', fontSize: '16px' }}/>, label: '企业业务知识库', onClick: handleOpenKBModal }] : []),
    ...(canConfigLLM ? [{ key: 'admin_center', style: menuItemStyle, icon: <SettingOutlined style={{ color: '#d4380d' }}/>, label: '系统中央控制台', onClick: () => { fetchSystemSettings(); fetchSystemUsers(); setIsLlmModalVisible(true); } }] : []),
    ...((canManageDB || canManageAsset || canViewKnowledgePanel || canConfigLLM) ? [{ type: 'divider' }] : []),
    { key: 'logout', style: menuItemStyle, danger: true, label: '安全退出登录', onClick: handleLogout }
  ];

  /**
   * 对可用表列表进行搜索过滤 + 排序处理（已选表置顶）。
   *
   * 使用 React.useMemo 缓存计算结果，避免每次渲染都重新排序。
   */
  const processedTables = React.useMemo(() => {
    let result = availableTables.filter(t =>
      t.name.toLowerCase().includes(assetSearchText.toLowerCase()) ||
      (t.comment && t.comment.toLowerCase().includes(assetSearchText.toLowerCase()))
    );

    if (showOnlySelected) {
      result = result.filter(t => selectedTables.includes(t.name));
    }

    result.sort((a, b) => {
      const aSelected = selectedTables.includes(a.name);
      const bSelected = selectedTables.includes(b.name);
      if (aSelected && !bSelected) return -1;
      if (!aSelected && bSelected) return 1;
      return 0;
    });

    return result;
  }, [availableTables, assetSearchText, showOnlySelected, selectedTables]);

  /**
   * 跨页全选当前搜索结果中的所有表。
   */
  const handleSelectAllFiltered = () => {
    const filteredKeys = processedTables.map(t => t.name);
    const newSelected = Array.from(new Set([...selectedTables, ...filteredKeys]));
    setSelectedTables(newSelected);
    message.success(`已跨页全选当前列表下的 ${filteredKeys.length} 张表`);
  };

  /**
   * 取消全选当前搜索结果中的表。
   */
  const handleDeselectAllFiltered = () => {
    const filteredKeys = processedTables.map(t => t.name);
    const newSelected = selectedTables.filter(key => !filteredKeys.includes(key));
    setSelectedTables(newSelected);
    message.info('已取消当前列表的选中状态');
  };

  if (!currentUser) {
    return (
      <div style={{ height: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#f0f2f5' }}>
        <Card style={{ width: 400, boxShadow: '0 8px 24px rgba(0,0,0,0.05)', borderRadius: 12 }} bodyStyle={{ padding: '32px 24px' }}>
          <div style={{ textAlign: 'center', marginBottom: 32 }}>
            <Title level={3} style={{ color: '#1677ff', margin: 0 }}>小蜂助手</Title>
            <div style={{ color: '#888', marginTop: 8 }}>自然语言驱动的新一代商业智能</div>
          </div>
          <Form form={loginForm} layout="vertical" onFinish={handleLogin}>
            <Form.Item name="tenant_id">
              <Input size="large" placeholder="企业标识 (普通用户必填；xiaofeng_admin 可留空)" />
            </Form.Item>
            <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
              <Input prefix={<UserOutlined style={{ color: '#bfbfbf' }} />} size="large" placeholder="账号 (admin / workspace / user)" />
            </Form.Item>
            <Form.Item name="password" rules={[{ required: true, message: '请输入密码' }]}>
              <Input.Password prefix={<LockOutlined style={{ color: '#bfbfbf' }} />} size="large" placeholder="密码" />
            </Form.Item>
            <Button type="primary" htmlType="submit" size="large" block>安全登录</Button>
          </Form>
        </Card>
      </div>
    );
  }

  // platform_admin 角色被物理劫持渲染专属后台
  if (currentUser && currentUser.role === 'platform_admin') {
    return <PlatformAdmin currentUser={currentUser} onLogout={handleLogout} />;
  }

  const activeSession = sessions.find(s => s.id === activeSessionId) || sessions[0];

  return (
    <Layout style={{ height: '100vh', overflow: 'hidden' }}>
      <Header style={{ background: '#fff', padding: '0 24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', borderBottom: '1px solid #f0f0f0', zIndex: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '24px' }}>
          <Title level={4} style={{ margin: 0, color: '#1677ff', fontWeight: 700, letterSpacing: '-0.5px' }}>小蜂助手</Title>
          <Space size="middle">
            <Button type={currentView === 'chat' ? 'primary' : 'text'} icon={<MessageOutlined />} onClick={() => setCurrentView('chat')} style={{ borderRadius: '6px' }}>数据探索</Button>
            <Button type={currentView === 'dashboard' ? 'primary' : 'text'} icon={<DashboardOutlined />} onClick={() => setCurrentView('dashboard')} style={{ borderRadius: '6px' }}>全局看板</Button>
          </Space>
        </div>

        <Space size="large">
          {currentDb && (
            <Tag color="blue" style={{ border: 'none', background: '#e6f4ff', color: '#1677ff', padding: '6px 10px', borderRadius: '6px', fontSize: '13px' }}>
              <DatabaseOutlined style={{ marginRight: 6 }} />
              {currentDb}
            </Tag>
          )}

          {savedLlms.length > 0 && (
            <Tag color="purple" style={{ border: 'none', background: '#f9f0ff', color: '#722ed1', padding: '4px 10px', borderRadius: '6px', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '6px' }}>
              <BulbOutlined />
              {canSwitchLlm ? (
                <Select
                  value={effectiveLlmId}
                  onChange={handleUserSwitchLlm}
                  size="small"
                  bordered={false}
                  dropdownMatchSelectWidth={false}
                  style={{ width: 'auto', minWidth: 100, marginLeft: -8, marginRight: -8 }}
                  options={savedLlms.map(llm => ({ label: llm.name, value: llm.id }))}
                />
              ) : (
                <span>{savedLlms.find(l => l.id === effectiveLlmId)?.name || "系统默认模型"}</span>
              )}
            </Tag>
          )}

          <Dropdown menu={{ items: userMenuItems }} placement="bottomRight" trigger={['click']} arrow>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', padding: '4px 8px', borderRadius: 6, transition: 'background 0.3s' }} className="user-dropdown">
              <div style={{ width: 34, height: 34, borderRadius: '50%', background: 'linear-gradient(135deg, #1677ff 0%, #0958d9 100%)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', boxShadow: '0 2px 8px rgba(22,119,255,0.2)' }}>
                <UserOutlined style={{ fontSize: '16px' }} />
              </div>
              <span style={{ fontWeight: 500, color: '#333', fontSize: '15px' }}>{currentUser.username}</span>
            </div>
          </Dropdown>
        </Space>
      </Header>

      <Layout>
        <Sider width={260} theme="light" style={{ borderRight: '1px solid #f0f0f0', display: currentView === 'chat' ? 'block' : 'none' }}>
          {/* 在 Sider 内部用 Flex 容器占满 100% 高度 */}
          <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>

            {/* 头部：新建探索按钮 */}
            <div style={{ padding: '16px' }}>
              <Button type="dashed" block icon={<PlusOutlined />} onClick={handleNewChat} style={{ height: '40px', borderColor: '#1677ff', color: '#1677ff' }}>新建探索</Button>
            </div>

            {/* 中间：历史会话列表（滚动容器） */}
            <div style={{ flex: 1, overflowY: 'auto', overflowX: 'hidden' }}>
              <Menu mode="inline" selectedKeys={[activeSessionId]} onClick={(e) => setActiveSessionId(e.key)} style={{ borderRight: 'none' }} items={getGroupedMenuItems()} />
            </div>

            {/* 底部：清空历史按钮 */}
            <div style={{ padding: '12px 16px', borderTop: '1px solid #f0f0f0' }}>
              <Button type="text" danger block icon={<ClearOutlined />} onClick={handleClearAllSessions} style={{ textAlign: 'left', color: '#ff4d4f' }}>
                清空历史记录
              </Button>
            </div>

          </div>
        </Sider>

        <Content style={{ padding: '24px', display: 'flex', flexDirection: 'column', background: '#f5f7fa', position: 'relative' }}>
          {currentView === 'chat' ? (
            <WorkspaceErrorBoundary resetKey={activeSessionId}><MainWorkspace
              currentDb={currentDb || "未连接数据库"}
              activeSessionId={activeSessionId}
              messages={Array.isArray(activeSession?.messages) ? activeSession.messages : []} setMessages={updateActiveSession}
              dashboards={dashboards} setDashboards={setDashboards}
              targetMsgId={targetMsgId} setTargetMsgId={setTargetMsgId}
              contextLen={contextLen}
              canViewSql={checkPermission('view_sql')}
              canEditSql={checkPermission('edit_sql')}
              myLlmId={effectiveLlmId}
              currentUser={currentUser}
            /></WorkspaceErrorBoundary>
          ) : (
            <Dashboard
              dashboards={dashboards}
              setDashboards={setDashboards}
              sessions={sessions}
              onJumpToChat={handleJumpToChat}
              onResurrectWidget={handleResurrectWidget}
            />
          )}
        </Content>
      </Layout>

      <Modal
        title="欢迎使用 小蜂助手" open={isWelcomeModalVisible}
        closable={false} keyboard={false} maskClosable={false} footer={null} width={500}
      >
        <div style={{ marginBottom: 24, color: '#666' }}>
          检测到您是首次使用，或者尚未挂载分析数据源。请选择您接下来的操作：
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <Button type="primary" size="large" icon={<PlayCircleOutlined />} onClick={handleSwitchToSampleDB} style={{ height: 60, fontSize: 16 }}>
            体验内置数据 (示例音乐库)
          </Button>
          {canManageDB && (
            <Button size="large" icon={<ApiOutlined />} onClick={openRemoteConnection} style={{ height: 60, fontSize: 16 }}>
              我有自己的数据 (连接远程数据库)
            </Button>
          )}
        </div>
      </Modal>

      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><SafetyCertificateOutlined style={{ color: '#52c41a' }} /> 配置数据源与系统环境</div>}
        open={isConfigModalVisible} onCancel={() => setIsConfigModalVisible(false)} footer={null} width={600}
      >
        <div style={{ marginBottom: 16, padding: '10px 12px', background: '#f6ffed', border: '1px solid #b7eb8f', borderRadius: 8, color: '#237804', fontSize: 13 }}>
          当前数据库类型：{currentDbType || '-'}，当前数据源：{currentDb || '未连接'}
        </div>

        <div style={{ marginBottom: 16, padding: '12px', background: '#fafafa', borderRadius: 8, border: '1px solid #f0f0f0' }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>已保存数据源（支持快速切换）</div>
          <div style={{ marginBottom: '12px' }}>
            <Select
              value={defaultDataSourceId || undefined}
              placeholder="请选择已保存数据源"
              style={{ width: '100%' }}
              onChange={setDefaultDataSourceId}
              options={savedDataSources.map(s => ({
                value: s.id,
                label: `${s.name} (${String(s.db_type || '').toUpperCase()})`
              }))}
            />
          </div>
          <Space wrap style={{ width: '100%' }}>
            <Button onClick={() => handleFillSourceToForm(defaultDataSourceId)} disabled={!defaultDataSourceId}>填充表单</Button>
            <Button type="primary" onClick={() => handleSwitchDataSource(defaultDataSourceId)} disabled={!defaultDataSourceId} loading={isConnectingDB}>一键切换</Button>
            <Popconfirm title="确认删除该数据源吗？" onConfirm={() => handleDeleteDataSource(defaultDataSourceId)} okText="删除" cancelText="取消" disabled={!defaultDataSourceId}>
              <Button danger disabled={!defaultDataSourceId}>删除</Button>
            </Popconfirm>
          </Space>
        </div>

        <Form form={configForm} layout="vertical" onFinish={handleConnectRealDB}>
          <div style={{ fontWeight: 'bold', fontSize: 15, marginBottom: 16, borderBottom: '1px solid #eee', paddingBottom: 8 }}>1. 业务数据库直连</div>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item label="数据库引擎" name="db_type" initialValue="mysql" rules={[{ required: true }]}>
                <Select onChange={handleDbTypeChange}>
                  <Select.Option value="mysql">MySQL</Select.Option>
                  <Select.Option value="postgresql">PostgreSQL</Select.Option>
                  <Select.Option value="sqlserver">SQL Server</Select.Option>
                  <Select.Option value="clickhouse">ClickHouse</Select.Option>
                  <Select.Option value="sqlite_file">SQLite 文件</Select.Option>
                  <Select.Option value="csv_file">CSV 文件</Select.Option>
                </Select>
              </Form.Item>
            </Col>
            {selectedConnectDbType === 'sqlite_file' ? (
              <Col span={16}>
                <Form.Item label="SQLite 文件路径" name="sqlite_path" rules={[{ required: true, message: '请输入 SQLite 文件绝对路径' }]}>
                  <Input placeholder="例如：/Users/xxx/data/demo.sqlite" />
                </Form.Item>
              </Col>
            ) : selectedConnectDbType === 'csv_file' ? (
              <Col span={16}>
                <Form.Item label="CSV 文件路径" name="csv_path" rules={[{ required: true, message: '请输入 CSV 文件绝对路径' }]}>
                  <Input placeholder="例如：/Users/xxx/data/sales.csv" />
                </Form.Item>
              </Col>
            ) : (
              <>
                <Col span={12}>
                  <Form.Item label="主机地址" name="host" rules={[{ required: true }]}><Input placeholder="IP或域名" /></Form.Item>
                </Col>
                <Col span={4}>
                  <Form.Item label="端口" name="port" initialValue="3306" rules={[{ required: true }]}><Input /></Form.Item>
                </Col>
              </>
            )}
          </Row>

          {selectedConnectDbType === 'csv_file' && (
            <Row gutter={16}>
              <Col span={12}><Form.Item label="导入后表名（可选）" name="csv_table_name"><Input placeholder="默认使用文件名" /></Form.Item></Col>
            </Row>
          )}

          {(selectedConnectDbType !== 'sqlite_file' && selectedConnectDbType !== 'csv_file') && (
            <Row gutter={16}>
              <Col span={8}><Form.Item label="用户名" name="username" rules={[{ required: true }]}><Input /></Form.Item></Col>
              <Col span={8}><Form.Item label="密码" name="password" rules={[{ required: true }]}><Input.Password /></Form.Item></Col>
              <Col span={8}><Form.Item label="数据库名" name="database" rules={[{ required: true }]}><Input /></Form.Item></Col>
            </Row>
          )}

          <Row gutter={16}>
            <Col span={16}><Form.Item label="数据源名称（可选）" name="source_name"><Input placeholder="例如：生产MySQL-订单库" /></Form.Item></Col>
            <Col span={8}><Form.Item label="保存到数据源池" name="save_source" valuePropName="checked" initialValue={true}><Checkbox>保存</Checkbox></Form.Item></Col>
          </Row>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 24 }}>
            <Button type="dashed" onClick={handleSwitchToSampleDB} icon={<PlayCircleOutlined />}>
              一键切回示例音乐库
            </Button>
            <Space size="middle">
              <Button onClick={() => setIsConfigModalVisible(false)}>取消</Button>
              <Button type="primary" htmlType="submit" loading={isConnectingDB} icon={<ApiOutlined />}>应用配置并连接</Button>
            </Space>
          </div>
        </Form>
      </Modal>

      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><BookOutlined style={{ color: '#1677ff' }} /> 业务知识库与术语字典</div>}
        open={isKBModalVisible} onCancel={() => setIsKBModalVisible(false)} footer={null} width={900} bodyStyle={{ padding: 0 }}
      >
        <Tabs defaultActiveKey={(canTrainPersonalKB || canTrainGlobalKB) ? "docs" : (canTrainSqlKB ? "sqls" : "schemas")} tabBarStyle={{ padding: '0 24px', marginBottom: 0, background: '#fafafa', borderBottom: '1px solid #f0f0f0' }}>

          {(canTrainPersonalKB || canTrainGlobalKB || canManageAsset) && (
            <Tabs.TabPane tab={<span>业务规则与术语</span>} key="docs">
              <div style={{ padding: '24px' }}>
                {(canTrainPersonalKB || canTrainGlobalKB) && (
                  <div style={{ background: '#f5f7fa', padding: '16px', borderRadius: '8px', border: '1px solid #e5e7eb', marginBottom: '20px' }}>
                    <div style={{ fontWeight: 600, marginBottom: 8, color: '#333' }}>录入新的业务黑话 / 指标公式</div>
                    <div style={{ marginBottom: 12 }}>
                       <Radio.Group value={ruleScope} onChange={e => setRuleScope(e.target.value)}>
                         {canTrainPersonalKB && <Radio value="tenant">企业专属 (同企业用户共同生效)</Radio>}
                         {canTrainGlobalKB && <Radio value="global">全局共享 (对所有人生效)</Radio>}
                       </Radio.Group>
                    </div>

                    <Input.TextArea
                      value={ruleText} onChange={e => setRuleText(e.target.value)}
                      placeholder="例如：高价值客户的定义是消费大于5000的user"
                      autoSize={{ minRows: 2, maxRows: 5 }} style={{ marginBottom: '12px', borderRadius: '6px' }}
                    />
                    <div style={{ textAlign: 'right' }}>
                      <Button type="primary" onClick={handleAddBusinessRule} loading={isTrainingRule} style={{ background: '#52c41a', borderColor: '#52c41a' }}>
                        让 AI 学习该规则
                      </Button>
                    </div>
                  </div>
                )}

                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px', alignItems: 'center' }}>
                  <span style={{ color: '#888', fontSize: '13px' }}>AI 将参考以下规则来理解专有术语和指标公式。</span>
                  <Space>
                    {canValidateKnowledge && (
                      <Button loading={validatingKnowledgeKind === 'docs'} icon={<SafetyCertificateOutlined />} onClick={() => handleValidateKnowledge('docs')}>
                        校验业务知识
                      </Button>
                    )}
                    <Input.Search
                      placeholder="语义检索 (如: 什么是高价值客户)"
                      allowClear
                      onSearch={handleSearchDoc}
                      style={{ width: 280 }}
                    />
                  </Space>
                </div>

                <Table
                  dataSource={searchDocResults !== null ? searchDocResults : docKnowledge}
                  rowKey="id" loading={isLoadingKB} pagination={{ pageSize: 4, showSizeChanger: false }} size="small"
                  columns={[
                    { title: '生效范围',
                      width: '12%',
                      filters: [
                        { text: '企业专属', value: 'tenant' },
                        { text: '全局共享', value: 'global' },
                        { text: '未标记 (旧数据)', value: 'unmarked' }
                      ],
                      onFilter: (value, record) => {
                        const content = record.content || '';
                        if (value === 'global') return content.startsWith('[GLOBAL]');
                        if (value === 'tenant') return content.startsWith('[TENANT:') || content.startsWith('[USER:');
                        if (value === 'unmarked') return !content.startsWith('[GLOBAL]') && !content.startsWith('[USER:') && !content.startsWith('[TENANT:');
                        return false;
                      },
                      render: (_, r) => {
                        if ((r.content || '').startsWith('[GLOBAL]')) return <Tag color="blue">全局共享</Tag>;
                        if ((r.content || '').startsWith('[TENANT:')) return <Tag color="orange">企业专属</Tag>;
                        if ((r.content || '').startsWith('[USER:')) return <Tag color="orange">个人旧数据</Tag>;
                        return <Tag color="default">未标记</Tag>;
                    }},
                    { title: '规则内容', dataIndex: 'content', width: '70%', render: text => {
                        const cleanText = (text || '').replace(/^\[GLOBAL\]\s*/, '').replace(/^\[USER:[^\]]+\]\s*/, '').replace(/^\[TENANT:[^\]]+\]\s*/, '');
                        return <ExpandableContent text={cleanText} />;
                    }},
                    { title: '操作', width: '15%', render: (_, r) => {
                        const hasRealId = r.id && !String(r.id).startsWith('search_');
                        if (!hasRealId) return <span style={{ color: '#ccc', fontSize: '12px' }}>未匹配原始条目</span>;
                        const isGlobal = (r.content || '').startsWith('[GLOBAL]');
                        const canEditThis = isGlobal ? canTrainGlobalKB : canTrainPersonalKB;

                        if (!canEditThis) return <span style={{ color: '#ccc', fontSize: '12px' }}>无修改权限</span>;

                        return (
                          <Space>
                            <Button type="text" style={{ color: '#1677ff' }} icon={<EditOutlined />} size="small" onClick={() => handleOpenEditKB(r, 'doc')}>编辑</Button>
                            <Popconfirm title="确认删除此规则？" onConfirm={() => handleDeleteKBItem(r.id)}><Button danger type="text" icon={<DeleteOutlined />} size="small">删除</Button></Popconfirm>
                          </Space>
                        );
                    }}
                  ]}
                />
              </div>
            </Tabs.TabPane>
          )}

          {canTrainSqlKB && (
            <Tabs.TabPane tab={<span>标准 SQL 经验库</span>} key="sqls">
              <div style={{ padding: '24px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px', alignItems: 'center' }}>
                  <span style={{ color: '#888', fontSize: '13px' }}>AI 将参考这些高质量的【提问-SQL】对提高准确率。</span>
                  <Space>
                    {canValidateKnowledge && (
                      <Button loading={validatingKnowledgeKind === 'sqls'} icon={<SafetyCertificateOutlined />} onClick={() => handleValidateKnowledge('sqls')}>
                        校验 SQL 经验
                      </Button>
                    )}
                    <Input.Search placeholder="语义检索 (如: 统计业绩最好)" allowClear onSearch={handleSearchKB} style={{ width: 280 }} />
                    <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsAddKBModalVisible(true)}>手动添加</Button>
                  </Space>
                </div>
                <Table
                  dataSource={searchSqlResults !== null ? searchSqlResults : sqlKnowledge} rowKey="id" loading={isLoadingKB} pagination={{ pageSize: 4, showSizeChanger: false }} size="small"
                  columns={[
                    { title: '典型提问', dataIndex: 'question', width: '25%', render: text => <strong style={{fontSize: 13}}>{text}</strong> },
                    { title: '标准 SQL', dataIndex: 'content', width: '55%', render: text => <ExpandableContent text={text} /> },
                    { title: '操作', width: '20%', render: (_, r) => {
                      const hasRealId = r.id && !String(r.id).startsWith('search_');
                      if (!hasRealId) return <span style={{ color: '#ccc', fontSize: '12px' }}>未匹配原始条目</span>;

                      if (!canTrainSqlKB) {
                        return <span style={{ color: '#ccc', fontSize: '12px' }}>无修改权限</span>;
                      }

                      return (
                        <Space>
                          <Button type="text" style={{ color: '#1677ff' }} icon={<EditOutlined />} size="small" onClick={() => handleOpenEditKB(r, 'sql')}>编辑</Button>
                          <Popconfirm title="确认移除？" onConfirm={() => handleDeleteKBItem(r.id)}><Button danger type="text" icon={<DeleteOutlined />} size="small">移除</Button></Popconfirm>
                        </Space>
                      );
                    }}
                  ]}
                />
              </div>
            </Tabs.TabPane>
          )}

          {canManageAsset && (
            <Tabs.TabPane tab={<span>表结构记忆</span>} key="schemas">
              <div style={{ padding: '24px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px', alignItems: 'center' }}>
                  <span style={{ color: '#888', fontSize: '13px' }}>这里展示已经写入 Vanna 的 DDL 结构，可用于核对表结构同步结果。</span>
                  <Space>
                    <Tag color="blue">{schemaKnowledge.length} 条</Tag>
                    <Button icon={<ReloadOutlined />} loading={isLoadingKB} onClick={fetchKBData}>刷新</Button>
                  </Space>
                </div>
                <Table
                  dataSource={schemaKnowledge}
                  rowKey="id"
                  loading={isLoadingKB}
                  pagination={{ pageSize: 4, showSizeChanger: false }}
                  size="small"
                  columns={[
                    {
                      title: '类型',
                      dataIndex: 'object_type',
                      width: '10%',
                      render: value => value === 'view' ? <Tag color="purple">视图</Tag> : <Tag color="geekblue">表</Tag>
                    },
                    {
                      title: '名称',
                      dataIndex: 'object_name',
                      width: '18%',
                      render: text => <span style={{ fontFamily: 'monospace', fontSize: 12, color: '#475467' }}>{text || '-'}</span>
                    },
                    {
                      title: '训练 ID',
                      dataIndex: 'id',
                      width: '20%',
                      render: text => <span style={{ fontFamily: 'monospace', fontSize: 12, color: '#475467' }}>{text}</span>
                    },
                    {
                      title: 'DDL',
                      dataIndex: 'content',
                      width: '42%',
                      render: text => <ExpandableContent text={text} />
                    },
                    {
                      title: '状态',
                      width: '10%',
                      render: (_, r) => r.training_data_error ? <Tag color="error">异常</Tag> : <Tag color="success">已训练</Tag>
                    }
                  ]}
                />
              </div>
            </Tabs.TabPane>
          )}

        </Tabs>
      </Modal>

      <Modal title="注入业务知识" open={isAddKBModalVisible} onOk={handleAddKBSubmit} confirmLoading={isAddingKB} onCancel={() => { setIsAddKBModalVisible(false); addKBForm.resetFields(); }} width={600}>
        <Form form={addKBForm} layout="vertical"><Form.Item name="question" label="用户提问" rules={[{ required: true }]}><Input /></Form.Item><Form.Item name="sql" label="标准 SQL" rules={[{ required: true }]}><Input.TextArea rows={6} /></Form.Item></Form>
      </Modal>

      <Modal
        title={editingItem?.type === 'doc' ? "编辑业务规则" : "编辑经验 SQL"} open={isEditKBModalVisible} onOk={handleEditKBSubmit} confirmLoading={isEditingKB} onCancel={() => setIsEditKBModalVisible(false)} width={700} destroyOnClose
      >
        <Form form={editKBForm} layout="vertical">
          {editingItem?.type === 'doc' ? (
            <Form.Item name="content" label="业务规则内容" rules={[{ required: true }]}><Input.TextArea rows={12} style={{ fontFamily: 'monospace' }} /></Form.Item>
          ) : (
            <>
              <Form.Item name="question" label="用户提问" rules={[{ required: true }]}><Input /></Form.Item>
              <Form.Item name="sql" label="标准 SQL" rules={[{ required: true }]}><Input.TextArea rows={8} style={{ fontFamily: 'monospace' }} /></Form.Item>
            </>
          )}
        </Form>
      </Modal>

      <Modal
        title={`自动校验结果：${knowledgeValidationResult?.kind === 'docs' ? '业务规则与术语' : '标准 SQL 经验库'}`}
        open={!!knowledgeValidationResult}
        onCancel={() => setKnowledgeValidationResult(null)}
        footer={
          <Space>
            <Button icon={<DownloadOutlined />} onClick={handleExportKnowledgeValidationWord}>导出 Word</Button>
            <Button icon={<DownloadOutlined />} onClick={handleExportKnowledgeValidationCsv}>导出 Excel CSV</Button>
            <Button onClick={() => setKnowledgeValidationResult(null)}>关闭</Button>
          </Space>
        }
        width={1180}
      >
        <div style={{ marginBottom: 12, color: '#666', fontSize: 13, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span>当前数据源方言：<Tag color="blue">{knowledgeValidationResult?.dialect || '-'}</Tag></span>
          <span>已校验 {knowledgeValidationResult?.items?.length || 0} 条知识</span>
          <span>问题 {knowledgeValidationResult?.issue_count ?? 0} 个</span>
          {knowledgeValidationResult?.record_id && <Tag color="purple">记录 {knowledgeValidationResult.record_id}</Tag>}
        </div>
        <Table
          size="small"
          rowKey="id"
          dataSource={knowledgeValidationResult?.items || []}
          pagination={{ pageSize: 5, showSizeChanger: false }}
          scroll={{ x: 1120 }}
          columns={[
            {
              title: '状态',
              dataIndex: 'status',
              width: 90,
              render: status => {
                const color = status === 'pass' ? 'success' : status === 'fail' ? 'error' : 'warning';
                const text = status === 'pass' ? '通过' : status === 'fail' ? '失败' : '关注';
                return <Tag color={color}>{text}</Tag>;
              }
            },
            {
              title: '知识条目',
              width: 380,
              render: (_, item) => (
                <div style={{ fontSize: 13 }}>
                  {knowledgeValidationResult?.kind === 'docs' ? (
                    <ExpandableContent text={item.content} />
                  ) : (
                    <>
                      <strong>{item.question || '-'}</strong>
                      <div style={{ marginTop: 8 }}><ExpandableContent text={item.sql} /></div>
                    </>
                  )}
                </div>
              )
            },
            {
              title: '校验摘要',
              width: 300,
              render: (_, item) => (
                <div style={{ fontSize: 13 }}>
                  <div>{item.summary || '无摘要'}</div>
                  <div style={{ marginTop: 6 }}>
                    <Tag color="default">结构 {item.related_ddl_count || 0}</Tag>
                    {(item.related_assets || []).slice(0, 3).map(asset => <Tag key={asset} color="geekblue">{asset}</Tag>)}
                  </div>
                </div>
              )
            },
            {
              title: '问题与建议',
              width: 350,
              render: (_, item) => {
                const issues = item.issues || [];
                if (!issues.length) return <span style={{ color: '#52c41a' }}>未发现明显问题</span>;
                return (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {issues.map((issue, idx) => (
                      <div key={`${item.id}_${idx}`} style={{ borderBottom: idx < issues.length - 1 ? '1px dashed #eee' : 'none', paddingBottom: 8 }}>
                        <Tag color={issue.severity === 'high' ? 'red' : issue.severity === 'medium' ? 'orange' : 'blue'}>{issue.category || 'other'}</Tag>
                        <div style={{ marginTop: 4 }}>{issue.message}</div>
                        {issue.suggestion && <div style={{ marginTop: 4, color: '#888' }}>建议：{issue.suggestion}</div>}
                      </div>
                    ))}
                  </div>
                );
              }
            },
          ]}
        />
      </Modal>

      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><AppstoreAddOutlined style={{ color: '#1677ff' }} /> 数据资产管家</div>}
        open={isAssetModalVisible} onCancel={() => setIsAssetModalVisible(false)} width={860}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ color: '#888' }}>已选中 {selectedTables?.length || 0} 张核心表</span>
            <Space>
              <Button icon={<DownloadOutlined />} loading={isExportingAssets} disabled={!selectedTables?.length} onClick={handleExportSelectedAssets}>导出勾选资产结构</Button>
              <Button onClick={() => setIsAssetModalVisible(false)}>稍后配置</Button>
              <Button type="primary" loading={isTrainingAssets} onClick={handleTrainTables}>将勾选的表结构同步给 AI</Button>
            </Space>
          </div>
        }
      >
        <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#e6f4ff', padding: '12px', borderRadius: '8px' }}>
          提示：请手动勾选您业务中最核心的实体表或视图，AI 将只针对勾选项进行深度学习。
        </div>
        <div style={{ marginBottom: 16, display: 'flex', gap: '16px', alignItems: 'center', flexWrap: 'wrap', background: '#fafafa', padding: '12px', borderRadius: '8px', border: '1px solid #f0f0f0' }}>
          <Input.Search
            placeholder="搜索表名或说明..."
            allowClear
            value={assetSearchText}
            onChange={(e) => setAssetSearchText(e.target.value)}
            style={{ width: 240 }}
          />
          <Checkbox checked={showOnlySelected} onChange={e => setShowOnlySelected(e.target.checked)}>
            仅看已同步
          </Checkbox>
          <div style={{ flex: 1 }} />
          <Space>
            <Button onClick={handleSelectAllFiltered} size="small" type="primary" ghost>全选 (跨页)</Button>
            <Button onClick={handleDeselectAllFiltered} size="small" danger>取消全选</Button>
          </Space>
        </div>
        <Table
          size="small"
          dataSource={processedTables}
          rowKey="name"
          pagination={{ pageSize: 8 }}
          rowSelection={{ selectedRowKeys: selectedTables, onChange: setSelectedTables, preserveSelectedRowKeys: true }}
          loading={isAssetLoading}
          locale={{ emptyText: isAssetLoading ? '正在嗅探底层成百上千张表及视图，这可能需要几十秒，请耐心等待...' : '未找到相关表数据' }}
          columns={[
            { title: '资产名称', dataIndex: 'name', width: '40%', render: (t, record) => (
              <Button type="link" icon={<EyeOutlined />} onClick={() => handleViewAssetSchema(record)} style={{ padding: 0, height: 'auto', fontFamily: 'monospace', fontSize: '14px', fontWeight: 700 }}>
                {t}
              </Button>
            ) },
            { title: '资产类型', dataIndex: 'type', width: '20%', render: type => (type === 'view' ? <Tag color="purple">数据视图</Tag> : <Tag color="cyan">实体表</Tag>) },
            { title: '业务说明', dataIndex: 'comment', width: '40%', render: t => <span style={{ color: '#888', fontSize: '13px' }}>{t || '-'}</span> },
          ]}
        />
      </Modal>

      <Modal
        title={`表结构定义：${assetSchemaModal.name}`}
        open={assetSchemaModal.open}
        onCancel={() => setAssetSchemaModal({ open: false, name: '', ddl: '' })}
        footer={<Button onClick={() => setAssetSchemaModal({ open: false, name: '', ddl: '' })}>关闭</Button>}
        width={760}
      >
        <Input.TextArea
          value={isAssetSchemaLoading ? '正在读取表结构定义...' : assetSchemaModal.ddl}
          readOnly
          autoSize={{ minRows: 12, maxRows: 24 }}
          style={{ fontFamily: 'monospace', fontSize: 13 }}
        />
      </Modal>

      {/* 系统中央控制台 */}
      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><SettingOutlined style={{ color: '#d4380d' }} /> 系统中央控制台 (System Settings)</div>}
        open={isLlmModalVisible} onCancel={() => setIsLlmModalVisible(false)} footer={null} width={800} bodyStyle={{ padding: 0 }}
      >
        <Tabs defaultActiveKey="users" tabPosition="left" tabBarStyle={{ textAlign: 'left', width: 140 }} style={{ height: 440 }}>

          <Tabs.TabPane tab={<span><TeamOutlined /> 系统用户池</span>} key="users">
            <div style={{ padding: '16px 24px', height: '100%', overflowY: 'auto' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                <div style={{ color: '#666', fontSize: 13 }}>管理系统实体账号。</div>
                <Input.Search placeholder="搜索用户名..." allowClear onChange={(e) => setUserSearchText(e.target.value)} style={{ width: 220 }} />
              </div>
              <Row gutter={24}>
                <Col span={15}>
                  <Table
                    size="small" dataSource={systemUsers.filter(u => u.username.toLowerCase().includes(userSearchText.toLowerCase()))} rowKey="username" loading={isLoadingUsers} pagination={{ pageSize: 4 }}
                    columns={[
                      { title: '登录名', dataIndex: 'username', width: '35%', ellipsis: true, render: t => (
                          <Popover placement="topLeft" trigger="hover" content={<span style={{ cursor: 'text', userSelect: 'all', color: '#1677ff', fontWeight: 500, fontFamily: 'monospace', fontSize: '14px' }}>{t}</span>}>
                            <strong style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', cursor: 'pointer' }}>{t}</strong>
                          </Popover>
                      )},
                      { title: '角色分配', dataIndex: 'role', width: '35%', render: (role, record) => (
                        <Select value={role} style={{ width: 110 }} onChange={(newRole) => handleRoleChange(record.username, newRole)} disabled={record.username === 'admin'} >
                          <Select.Option value="admin"><span style={{ color: '#cf1322' }}>系统管理员</span></Select.Option>
                          <Select.Option value="workspace_admin"><span style={{ color: '#d46b08' }}>空间管理员</span></Select.Option>
                          <Select.Option value="user"><span style={{ color: '#096dd9' }}>普通业务员</span></Select.Option>
                        </Select>
                      )},
                      { title: '移除账号', key: 'action', width: '25%', render: (_, record) => (
                          <Popconfirm title={`确定要删除账号 [${record.username}] 吗？`} onConfirm={() => handleDeleteUser(record.username)} disabled={record.username === 'admin'}>
                            <Button danger type="text" icon={<DeleteOutlined />} size="small" disabled={record.username === 'admin'}>删除</Button>
                          </Popconfirm>
                      )}
                    ]}
                  />
                </Col>
                <Col span={9}>
                  <Card title={<><UserAddOutlined /> 新增用户</>} size="small" style={{ background: '#fafafa' }}>
                    <Form form={addUserForm} layout="vertical" onFinish={handleAddUser}>
                      <Form.Item name="username" label="账号" rules={[{ required: true }]} style={{marginBottom: 8}}><Input size="small" /></Form.Item>
                      <Form.Item name="password" label="密码" rules={[{ required: true }]} style={{marginBottom: 8}}><Input.Password size="small" /></Form.Item>
                      <Form.Item name="role" label="角色" initialValue="user" style={{marginBottom: 16}}>
                        <Select size="small">
                          <Select.Option value="admin">系统管理员</Select.Option>
                          <Select.Option value="workspace_admin">空间管理员</Select.Option>
                          <Select.Option value="user">普通业务员</Select.Option>
                        </Select>
                      </Form.Item>
                      <Button type="primary" htmlType="submit" size="small" block>创建并入库</Button>
                    </Form>
                  </Card>
                </Col>
              </Row>
            </div>
          </Tabs.TabPane>

          <Tabs.TabPane tab={<span><BulbOutlined /> AI 引擎池</span>} key="llm">
            <div style={{ padding: '16px 24px', height: '100%', overflowY: 'auto' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <div style={{ color: '#666', fontSize: 13 }}>管理系统的可用大模型资产池。</div>
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsAddLlmModalVisible(true)} size="small">新增模型节点</Button>
              </div>

              <Table
                size="small" dataSource={savedLlms} rowKey="id" pagination={false} bordered
                scroll={{ y: 140, x: 400 }}
                columns={[
                  { title: '默认', key: 'is_default', width: '10%', align: 'center', render: (_, record) => <Radio checked={record.id === defaultLlmId} onChange={() => handleSetDefaultLlm(record.id)} /> },
                  { title: '别名', dataIndex: 'name', width: '25%', ellipsis: true, render: (text, record) => <Popover content={<span style={{ userSelect: 'all' }}>{text}</span>}><span style={{ cursor: 'pointer', fontWeight: record.id === defaultLlmId ? 'bold' : 'normal', color: record.id === defaultLlmId ? '#1677ff' : 'inherit' }}>{text}</span></Popover> },
                  { title: '模型名', dataIndex: 'model', width: '20%', ellipsis: true, render: t => <Popover content={<span style={{ cursor: 'text', userSelect: 'all', color: '#1677ff', fontFamily: 'monospace' }}>{t}</span>} placement="topLeft" trigger="hover"><span style={{ fontFamily: 'monospace', cursor: 'pointer' }}>{t}</span></Popover> },
                  { title: 'Base URL', dataIndex: 'base_url', width: '25%', ellipsis: true, render: t => <Popover content={<span style={{ cursor: 'text', userSelect: 'all' }}>{t}</span>}><span style={{ cursor: 'pointer' }}>{t}</span></Popover> },
                  { title: '操作', key: 'action', width: '20%', align: 'center', render: (_, record) => {
                      const isEnvNode = record.id.startsWith('env_llm_');
                      return (
                        <Popconfirm title="确定彻底移除此节点？" onConfirm={() => handleDeleteLlm(record.id)} disabled={record.id === defaultLlmId || isEnvNode}>
                          <Button danger type="text" icon={<DeleteOutlined />} size="small" disabled={record.id === defaultLlmId || isEnvNode}>删除</Button>
                        </Popconfirm>
                      );
                    }
                  }
                ]}
              />

              <Divider orientation="left" plain style={{ color: '#888', fontSize: '12px', margin: '16px 0 12px 0' }}>核心运转参数 (全局生效)</Divider>

              <Form form={llmForm} layout="vertical" onFinish={handleSaveSettings}>
                <Row gutter={16}>
                  <Col span={8}>
                    <Form.Item label="基础检索发散度" name="temperature" tooltip="控制 SQL 生成与总结。建议 0.1" style={{ marginBottom: 12 }}>
                      <Input type="number" step="0.1" max="1" min="0" addonBefore="严谨" />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item label="深度洞察发散度" name="temperature_analyze" tooltip="控制 AI 分析报告的创造力。建议 0.2" style={{ marginBottom: 12 }}>
                      <Input type="number" step="0.1" max="1" min="0" addonBefore="适中" />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item label="推荐问题发散度" name="temperature_suggest" tooltip="控制建议问题的脑洞。建议 0.8" style={{ marginBottom: 12 }}>
                      <Input type="number" step="0.1" max="1" min="0" addonBefore="创造" />
                    </Form.Item>
                  </Col>
                </Row>

                <Row gutter={16} align="bottom">
                  <Col span={8}>
                    <Form.Item label="会话上下文轮数" name="context_len" tooltip="携带历史记录数量" style={{ marginBottom: 0 }}>
                      <Input type="number" max="20" min="1" addonAfter="轮对话" />
                    </Form.Item>
                  </Col>
                  <Col span={16} style={{ textAlign: 'right' }}>
                    <Button type="primary" htmlType="submit">保存全局参数</Button>
                  </Col>
                </Row>
              </Form>

              <Modal title="新增 AI 模型节点" open={isAddLlmModalVisible} onOk={() => addLlmForm.submit()} onCancel={() => { setIsAddLlmModalVisible(false); addLlmForm.resetFields(); }} destroyOnClose>
                <Form form={addLlmForm} layout="vertical" onFinish={handleAddLlm}>
                  <Form.Item label="展示别名" name="name" rules={[{ required: true }]}><Input placeholder="如: 通义千问 Max" /></Form.Item>
                  <Form.Item label="模型调用名" name="model" rules={[{ required: true }]}><Input placeholder="如: qwen-max" /></Form.Item>
                  <Form.Item
                    label="Base URL"
                    name="base_url"
                    rules={[{ required: true }]}
                    tooltip="为保证 OpenAI 官方 SDK 路由兼容，非特殊情况请务必以 /v1 结尾"
                  ><Input placeholder="如: https://api.deepseek.com/v1" /></Form.Item>
                  <Form.Item label="API Key" name="api_key" rules={[{ required: true }]}><Input.Password placeholder="安全密钥" /></Form.Item>
                </Form>
              </Modal>
            </div>
          </Tabs.TabPane>

          <Tabs.TabPane tab={<span><SafetyCertificateOutlined /> 数据安全熔断</span>} key="security">
            <div style={{ padding: '16px 24px' }}>
               <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#e6f4ff', padding: '12px', borderRadius: '8px' }}>
                为防止恶意查询或 SQL 导致库瘫痪，请设置系统级的物理熔断阈值。
               </div>
               <Form form={securityForm} layout="vertical" onFinish={handleSaveSettings} initialValues={{ max_limit: 500, timeout: 30 }}>
                 <Form.Item label="单次查询最大返回行数" name="max_limit" tooltip="系统将在大模型 SELECT 结尾追加此 LIMIT"><Input type="number" suffix="行" /></Form.Item>
                 <Form.Item label="全局查询超时时间" name="timeout"><Input type="number" suffix="秒" /></Form.Item>
                 <Button type="primary" htmlType="submit">应用安全规则</Button>
               </Form>
            </div>
          </Tabs.TabPane>

          <Tabs.TabPane tab={<span><LockOutlined /> 角色权限管控</span>} key="roles">
            <style>{`.compact-rbac-table .ant-table-tbody > tr > td { padding: 4px 8px !important; }`}</style>
            <div style={{ display: 'flex', flexDirection: 'column', height: '400px' }}>
              <div style={{ padding: '16px 20px', height: '100%', overflowY: 'auto' }}>
                <Table
                  size="small" pagination={false}
                  dataSource={[
                    { key: 'manage_db', action: '切换/挂载业务数据库' },
                    { key: 'manage_asset', action: '数据资产管家 (同步表结构)' },
                    { key: 'train_kb_personal', action: '录入/修改企业专属业务规则' },
                    { key: 'train_kb_global', action: '录入/修改全局共享业务规则' },
                    { key: 'train_kb_sql', action: '录入/修改标准 SQL 经验库' },
                    { key: 'config_llm', action: '修改底层大模型节点' },
                    { key: 'switch_llm', action: '允许切换当前工作的大模型' },
                    { key: 'ai_analysis', action: '调用 AI 深度分析' },
                    { key: 'view_sql', action: '查看底层 SQL 源码' },
                    { key: 'edit_sql', action: '手动修改并执行 SQL' }
                  ]}
                  columns={[
                    { title: '系统操作', dataIndex: 'action', width: '40%' },
                    { title: '系统管理员', dataIndex: 'admin', render: () => <Checkbox checked={true} disabled /> },
                    { title: '空间管理员', dataIndex: 'workspace', render: (_, r) => <Checkbox checked={Array.isArray(rbacData?.workspace_admin) && rbacData.workspace_admin.includes(r.key)} onChange={(e) => handleRbacChange('workspace_admin', r.key, e.target.checked)} />},
                    { title: '普通业务员', dataIndex: 'user', render: (_, r) => <Checkbox checked={Array.isArray(rbacData?.user) && rbacData.user.includes(r.key)} onChange={(e) => handleRbacChange('user', r.key, e.target.checked)} />}
                  ]}
                />
              </div>
              <div style={{ padding: '12px 24px', borderTop: '1px solid #f0f0f0', textAlign: 'right', background: '#fff' }}>
                <Button type="primary" onClick={() => handleSaveSettings({})}>保存权限树</Button>
              </div>
            </div>
          </Tabs.TabPane>
        </Tabs>
      </Modal>
    </Layout>
  );
}
