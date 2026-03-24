import React, { useState, useEffect, useRef } from 'react';
import { Layout, Menu, Button, Typography, Space, Popover,
  Tooltip, Dropdown, Modal, Input, message, Form, Checkbox,
  Select, Table, Popconfirm, Card, Row, Col, Tag, Divider, Tabs, Switch } from 'antd'; 
import { 
  MessageOutlined, DashboardOutlined, PlusOutlined, 
  SettingOutlined, UserOutlined, DatabaseOutlined, BookOutlined,
  MoreOutlined, EditOutlined, DeleteOutlined, PushpinOutlined, BulbOutlined, 
  ClearOutlined, LockOutlined, SafetyCertificateOutlined, ApiOutlined,
  PlayCircleOutlined, TeamOutlined, UserAddOutlined, AppstoreAddOutlined
} from '@ant-design/icons';
import axios from 'axios';
import MainWorkspace from './components/MainWorkspace';
import Dashboard from './components/Dashboard';

const { Header, Sider, Content } = Layout;
const { Title } = Typography;

// 智能折叠与内部滚动组件
const ExpandableContent = ({ text }) => {
  const [expanded, setExpanded] = useState(false);
  // 创建一个 Ref 来抓取内部的滚动容器
  const contentRef = useRef(null); 
  // 字数超过 100，或者换行超过 2 行，就认为是长文本
  const isLong = text && (text.length > 100 || text.split('\n').length > 2);

  // 监听 expanded 状态，只要变成 false（收起），立刻归零滚动条
  useEffect(() => {
    if (!expanded && contentRef.current) {
      // 加上一点微小的延迟，让重置动作和 CSS 动画配合得更丝滑
      setTimeout(() => {
        contentRef.current.scrollTop = 0;
      }, 50);
    }
  }, [expanded]);

  return (
    <div style={{ background: '#f5f7fa', padding: '12px', borderRadius: '6px', border: '1px solid #e5e7eb' }}>
      <div 
        ref={contentRef} // 将 ref 绑定到滚动容器上
        style={{
          maxHeight: expanded ? '250px' : '60px', // 展开时最大250px，收起时40px
          overflowY: expanded ? 'auto' : 'hidden',// 展开后出现内部滚动条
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
  // ==========================================
  // 1. 全局用户与认证体系 (RBAC)
  // ==========================================
  const [currentUser, setCurrentUser] = useState(() => {
    const saved = localStorage.getItem('currentUser');
    return saved ? JSON.parse(saved) : null; 
  });

  // 用来在前端暂存和操作的权限树状态
  const [rbacData, setRbacData] = useState({ admin: [], workspace_admin: [], user: [] });
  
  const [loginForm] = Form.useForm();

  const isSystemAdmin = currentUser?.role === 'admin'; 
  
  // ==========================================
  // 2. 动态权限计算引擎
  // ==========================================
  const checkPermission = (featureKey) => {
    // 用户未登录，直接 false
    if (!currentUser) return false;
    // 超级管理员永远放行
    if (currentUser.role === 'admin') return true; 
    // 如果权限树状态由于某种原因丢失或不是对象，安全拦截
    if (!rbacData || typeof rbacData !== 'object') return false;
    
    const rolePermissions = rbacData[currentUser.role] || [];
    return Array.isArray(rolePermissions) ? rolePermissions.includes(featureKey) : false;
  };

  // 根据动态引擎算出各个大模块的渲染开关
  const canManageDB = checkPermission('manage_db');
  const canManageAsset = checkPermission('manage_asset');
  const canTrainKB = checkPermission('train_kb');
  const canConfigLLM = checkPermission('config_llm');

  // ==========================================
  // 3. 核心状态
  // ==========================================

  const [isAssetModalVisible, setIsAssetModalVisible] = useState(false);
  const [availableTables, setAvailableTables] = useState([]);
  const [selectedTables, setSelectedTables] = useState([]);
  const [isTrainingAssets, setIsTrainingAssets] = useState(false);

  const [assetSearchText, setAssetSearchText] = useState(''); 

  const [isLlmModalVisible, setIsLlmModalVisible] = useState(false); // 新增：LLM配置弹窗
  const [llmForm] = Form.useForm();
  const [isConfiguringLLM, setIsConfiguringLLM] = useState(false);
  const [currentLlm, setCurrentLlm] = useState(''); // 保存当前模型名称
  const [contextLen, setContextLen] = useState(4);
  

  // 安全防线表单实例
  const [securityForm] = Form.useForm();

  // 拉取系统全局配置
  const fetchSystemSettings = async () => {
    try {
      const res = await axios.get('http://localhost:8080/api/system_settings');
      // 将后端的数据回显到两个 Tab 的表单中
      llmForm.setFieldsValue({
        base_url: res.data.base_url,
        model: res.data.model,
        temperature: res.data.temperature,
        context_len: res.data.context_len
      });
      securityForm.setFieldsValue({ 
        max_limit: res.data.max_limit,
        timeout: res.data.timeout
      });
      if (res.data.rbac_policies) {
        setRbacData(res.data.rbac_policies);
      }
    } catch(e) { console.error("无法拉取系统配置", e); }
  };

  // 统一的保存设置函数
  const handleSaveSettings = async (values) => {
     try {
       const payload = { ...values };
       // 清理空值的逻辑
       if (!payload.api_key) delete payload.api_key;
       if (!payload.base_url) delete payload.base_url;
       if (!payload.model) delete payload.model;

       // 把 React 状态里的权限树强行塞进请求体
       payload.rbac_policies = rbacData; 

       const res = await axios.post('http://localhost:8080/api/system_settings', payload);
       message.success("系统全局设置已保存生效！");
       if (res.data.current_llm) setCurrentLlm(res.data.current_llm);
       if (payload.context_len) setContextLen(payload.context_len);
     } catch (error) {
       message.error(`保存失败: ${error.response?.data?.detail || error.message}`);
     }
   };

  const [currentView, setCurrentView] = useState('chat'); 
  const [currentDb, setCurrentDb] = useState(''); 
  const [isWelcomeModalVisible, setIsWelcomeModalVisible] = useState(false); 

  // 用于追踪最新一次的资产拉取请求，防止竞态覆盖
  const assetRequestRef = useRef(null); 
  const [isAssetLoading, setIsAssetLoading] = useState(false); // 控制表格的加载动画
  
  const [sessions, setSessions] = useState([{ id: `session_${Date.now()}`, title: '新对话', messages: [], timestamp: Date.now() }]);
  const [activeSessionId, setActiveSessionId] = useState(sessions[0]?.id);
  const [dashboards, setDashboards] = useState([{ id: 'db_1', name: '全局大盘', items: [] }]);
  const [targetMsgId, setTargetMsgId] = useState(null);

  const [isConfigModalVisible, setIsConfigModalVisible] = useState(false);
  const [configForm] = Form.useForm();
  const [isConnectingDB, setIsConnectingDB] = useState(false);
  const [isKBModalVisible, setIsKBModalVisible] = useState(false);
  const [kbData, setKbData] = useState([]);
  const [searchSqlResults, setSearchSqlResults] = useState(null); // 保存向量检索的结果
  const [isLoadingKB, setIsLoadingKB] = useState(false);
  const [isAddKBModalVisible, setIsAddKBModalVisible] = useState(false);
  const [addKBForm] = Form.useForm();
  const [isAddingKB, setIsAddingKB] = useState(false);

  // === 业务规则训练状态 ===
  const [ruleText, setRuleText] = useState('');
  const [isTrainingRule, setIsTrainingRule] = useState(false);

  // === 系统元数据库-用户权限管理状态 ===
  const [isUserManageModalVisible, setIsUserManageModalVisible] = useState(false);
  const [systemUsers, setSystemUsers] = useState([]);
  const [isLoadingUsers, setIsLoadingUsers] = useState(false);
  const [addUserForm] = Form.useForm();

  const [userSearchText, setUserSearchText] = useState('');

  // === 知识库编辑引擎状态 ===
  const [isEditKBModalVisible, setIsEditKBModalVisible] = useState(false);
  const [editKBForm] = Form.useForm();
  const [editingItem, setEditingItem] = useState(null); 
  const [isEditingKB, setIsEditingKB] = useState(false);

  // 打开编辑弹窗并回显数据
  const handleOpenEditKB = (record, type) => {
    setEditingItem({ ...record, type });
    if (type === 'doc') {
      editKBForm.setFieldsValue({ content: record.content });
    } else {
      editKBForm.setFieldsValue({ question: record.question, sql: record.content });
    }
    setIsEditKBModalVisible(true);
  };

  // 提交修改
  const handleEditKBSubmit = async () => {
    try {
      const values = await editKBForm.validateFields();
      setIsEditingKB(true);

      // 先删除旧的向量数据
      await axios.delete(`http://localhost:8080/api/training/${editingItem.id}`);

      // 再根据类型把修改后的内容重新打入向量库
      if (editingItem.type === 'doc') {
        await axios.post('http://localhost:8080/api/train_doc', { content: values.content });
      } else {
        await axios.post('http://localhost:8080/api/training', { question: values.question, sql: values.sql });
      }

      message.success("修改成功！AI 已经记住了新的规则。");
      setIsEditKBModalVisible(false);
      fetchKBData(); // 刷新列表
    } catch (error) {
      message.error(`修改失败: ${error.message}`);
    } finally {
      setIsEditingKB(false);
    }
  };

  // === 初始化只获取全局状态 ===
  const loadUserData = async (username) => {
    try {
      const res = await axios.get('http://localhost:8080/api/status');
      setCurrentDb(res.data.active_db); 
      setCurrentLlm(res.data.current_llm);
      
      // 拉取系统的RBAC权限
      const resSettings = await axios.get('http://localhost:8080/api/system_settings');
      if (resSettings.data.rbac_policies) {
        setRbacData(resSettings.data.rbac_policies);
      }
      if (resSettings.data.context_len) {
        setContextLen(resSettings.data.context_len);
      }

      // 前端拦截大模型配置状态
      if (res.data.llm_configured === false) {
        // 先判断当前登录的是不是系统管理员
        const savedUser = JSON.parse(localStorage.getItem('currentUser'));
        if (savedUser?.role === 'admin') {
          message.warning("检测到系统未配置大模型密钥，请先完成初始化！", 5);
          setIsLlmModalVisible(true); // 自动弹出配置窗口
        } else {
          message.error("系统维护中：管理员尚未配置底层 AI 节点，您目前无法进行数据探索。", 5);
        }
      }
    } catch (error) {
      console.error("无法获取后端状态", error);
      setIsWelcomeModalVisible(true); 
    }
  };

  useEffect(() => {
    if (currentUser) loadUserData(currentUser.username);
  }, []);

  // === 切换数据库时，强行刷新【对话记录】和【专属看板】 ===
  useEffect(() => {
    if (currentUser && currentDb) {
      const dbKey = `chatSessions_${currentUser.username}_${currentDb}`;
      const savedSessions = localStorage.getItem(dbKey);
      let targetSessionId;
      if (savedSessions) {
        const parsed = JSON.parse(savedSessions);
        setSessions(parsed);
        targetSessionId = parsed[0]?.id;
      } else {
        const initSession = [{ id: `session_${Date.now()}`, title: '新探索', messages: [], timestamp: Date.now() }];
        setSessions(initSession);
        targetSessionId = initSession[0].id;
      }
      setActiveSessionId(targetSessionId);
      setCurrentView('chat');

      const dashKey = `dashboards_${currentUser.username}_${currentDb}`;
      const savedDashboards = localStorage.getItem(dashKey);
      setDashboards(savedDashboards ? JSON.parse(savedDashboards) : [{ id: 'db_1', name: `${currentDb.split(':')[0]} 分析大盘`, items: [] }]);
    }
  }, [currentDb, currentUser]);

  // === 数据变动时，存入带数据库后缀的专属沙箱 ===
  useEffect(() => {
    if (currentUser && currentDb) {
      localStorage.setItem(`chatSessions_${currentUser.username}_${currentDb}`, JSON.stringify(sessions));
      localStorage.setItem(`dashboards_${currentUser.username}_${currentDb}`, JSON.stringify(dashboards));
      localStorage.setItem(`currentDb_${currentUser.username}`, currentDb);
    }
  }, [sessions, dashboards, currentDb, currentUser]);

  const handleLogin = async (values) => {
    try {
      const response = await axios.post('http://localhost:8080/api/login', values);
      const userObj = {
        username: response.data.username,
        role: response.data.role,
        hide_sql_source: !!response.data.hide_sql_source
      };
      
      setCurrentUser(userObj);
      localStorage.setItem('currentUser', JSON.stringify(userObj));
      message.success(`欢迎回来，${userObj.username}！当前角色: ${userObj.role}`);
      
      loadUserData(userObj.username);
    } catch (error) {
      message.error(error.response?.data?.detail || "登录失败，请检查账号密码或后端服务");
    }
  };

  const fetchSystemUsers = async () => {
    setIsLoadingUsers(true);
    try {
      const res = await axios.get('http://localhost:8080/api/users');
      setSystemUsers(res.data);
    } catch (error) { message.error("拉取系统用户失败"); }
    finally { setIsLoadingUsers(false); }
  };

  const handleOpenUserManage = () => {
    setIsUserManageModalVisible(true);
    fetchSystemUsers();
  };

  // === 独立处理全局 LLM 配置更新 ===
  const handleConfigLLMSubmit = async (values) => {
    setIsConfiguringLLM(true);
    try {
      const res = await axios.post('http://localhost:8080/api/config_llm', values);
      message.success("大模型底层节点已全局切换成功！");
      setCurrentLlm(res.data.current_llm); //
      setIsLlmModalVisible(false);
    } catch (error) {
      message.error(`大模型配置失败: ${error.response?.data?.detail || error.message}`);
    } finally {
      setIsConfiguringLLM(false);
    }
  };

  const handleRoleChange = async (username, newRole) => {
    try {
      await axios.put(`http://localhost:8080/api/users/${username}/role`, { role: newRole });
      message.success(`已成功更新 ${username} 的权限角色`);
      fetchSystemUsers(); 
    } catch (error) {
      message.error(error.response?.data?.detail || "更新权限失败");
    }
  };

  const handleHideSqlChange = async (username, hideSqlSource) => {
    try {
      await axios.put(`http://localhost:8080/api/users/${username}/hide_sql`, {
        hide_sql_source: hideSqlSource,
        operator_username: currentUser?.username
      });
      message.success(`已更新 ${username} 的 SQL 源码权限`);
      fetchSystemUsers();

      if (currentUser?.username === username) {
        const updatedCurrentUser = { ...currentUser, hide_sql_source: hideSqlSource };
        setCurrentUser(updatedCurrentUser);
        localStorage.setItem('currentUser', JSON.stringify(updatedCurrentUser));
      }
    } catch (error) {
      message.error(error.response?.data?.detail || '更新 SQL 源码权限失败');
    }
  };

  const handleAddUser = async (values) => {
    try {
      await axios.post('http://localhost:8080/api/users', values);
      message.success(`成功创建新用户 ${values.username}`);
      addUserForm.resetFields();
      fetchSystemUsers();
    } catch (error) {
      message.error(error.response?.data?.detail || "创建用户失败");
    }
  };

  const handleDeleteUser = async (targetUsername) => {
    try {
      await axios.delete(`http://localhost:8080/api/users/${targetUsername}`);
      message.success(`用户 [${targetUsername}] 已被彻底删除`);
      fetchSystemUsers(); // 瞬间刷新表格，让该用户从页面消失
    } catch (error) {
      message.error(`删除失败: ${error.response?.data?.detail || error.message}`);
    }
  };

  const handleLogout = () => {
    setCurrentUser(null);
    localStorage.removeItem('currentUser');
    message.info("已安全退出登录");
  };

  const selectSampleDb = () => {
    setCurrentDb('示例音乐库 (Chinook)');
    setIsWelcomeModalVisible(false);
    message.success("已自动挂载示例数据库，您可以开始探索了！");
  };

  const openRemoteConnection = () => {
    setIsWelcomeModalVisible(false);
    setIsConfigModalVisible(true);
  };

  const openAssetManager = async (targetDbName = null) => {
    const dbToCheck = (targetDbName && typeof targetDbName === 'string') ? targetDbName : currentDb;
    
    if (!dbToCheck || dbToCheck.includes('示例')) {
      return message.warning("请先连接真实的远程业务数据库！");
    }
    setAssetSearchText(''); 

    setIsAssetModalVisible(true);
    setIsAssetLoading(true); 
    setAvailableTables([]);  
    setSelectedTables([]); // 将勾选状态清空

    const currentRequestId = `${dbToCheck}_${Date.now()}`;
    assetRequestRef.current = currentRequestId;

    try {
      const res = await axios.get('http://localhost:8080/api/tables');

      if (assetRequestRef.current !== currentRequestId) {
        console.warn(`[拦截] 已丢弃过期的表结构请求: ${currentRequestId}`);
        return; 
      }
      setAvailableTables(res.data.tables);
      
      // 以 AI 真实的记忆为准，回显勾选状态
      if (res.data.trained_tables) {
        setSelectedTables(res.data.trained_tables);
      }
    } catch (error) {
      if (assetRequestRef.current === currentRequestId) {
        message.error("拉取数据库表结构失败");
      }
    } finally {
      if (assetRequestRef.current === currentRequestId) {
        setIsAssetLoading(false); 
      }
    }
  };

  const handleConnectRealDB = async (values) => {
    setIsConnectingDB(true);
    try {
      await axios.post('http://localhost:8080/api/connect_db', values);
      
      const newDbNameStr = `${values.db_type}: ${values.database}`;
      setCurrentDb(newDbNameStr);
      
      message.success(`已成功连接到远程数据库 [${values.database}] 并更新环境！`);
      setIsConfigModalVisible(false);
      
      setTimeout(() => {
        // 通过独占锁判断，实现仅第一次挂载库时自动弹出资产管家
        const connectFlagKey = `has_connected_before_${currentUser?.username}_${newDbNameStr}`;
        const hasConnectedBefore = localStorage.getItem(connectFlagKey);

        if (!hasConnectedBefore) {
          // 只要触发过一次，就打上死锁标记！
          // 以后不管用户是点了保存还是取消跳过，再连这个库都不会自动弹窗了！
          localStorage.setItem(connectFlagKey, 'true');
          openAssetManager(newDbNameStr);
        }
      }, 500);
      
    } catch (error) {
      message.error(`配置失败: ${error.response?.data?.detail || error.message}`);
    } finally {
      setIsConnectingDB(false);
    }
  };

  const handleTrainTables = async () => {
    // 允许提交空数组，这意味着用户清空了所有表
    setIsTrainingAssets(true);
    try {
      // 1. 发送同步表结构的请求
      const res = await axios.post('http://localhost:8080/api/train_tables', { tables: selectedTables });
      
      // 2. 将最新的勾选状态持久化存入专属沙箱
      localStorage.setItem(`synced_tables_${currentUser.username}_${currentDb}`, JSON.stringify(selectedTables));
      
      setIsTrainingAssets(false); 
      setIsAssetModalVisible(false);
      
      // 3. 开启全局背景任务提示
      message.loading({ content: '资产挂载成功！AI 正在后台为您重新生成专属推荐问题...', key: 'refreshSugg', duration: 0 });
      
      try {
        // 这个耗时请求不再阻塞 UI 弹窗，而在后台悄悄运行
        await axios.post('http://localhost:8080/api/refresh_suggestions');
        message.success({ content: '专属推荐问题已更新！刷新工作区即可查看。', key: 'refreshSugg', duration: 3 });
        
        // 可选：触发全局刷新 state
        // setGlobalRefresh(prev => !prev); 
      } catch (e) {
        message.error({ content: '资产同步成功，但推荐问题自动更新失败，请稍后手动刷新', key: 'refreshSugg', duration: 4 });
      }
      
    } catch (error) {
      // 只有彻底失败了，才解除 loading 并把弹窗留着让用户看报错
      setIsTrainingAssets(false);
      message.error(`同步失败: ${error.response?.data?.detail || error.message}`);
    }
  };

  const handleSwitchToSampleDB = async () => {
    setIsConnectingDB(true);
    try {
      await axios.post('http://localhost:8080/api/connect_sample_db');
      setCurrentDb("示例音乐库 (Chinook)"); 
      message.success("已成功切回内置示例音乐库！");
      setIsConfigModalVisible(false);
      setIsWelcomeModalVisible(false);
    } catch (error) {
      message.error("切换失败，请检查后端服务");
    } finally {
      setIsConnectingDB(false);
    }
  };

  const handleAddBusinessRule = async () => {
    if (!ruleText.trim()) return message.warning("请输入业务规则说明哦！");
    setIsTrainingRule(true);
    try {
      const res = await axios.post('http://localhost:8080/api/train_doc', { content: ruleText });
      message.success(res.data.message);
      setRuleText(''); 
      fetchKBData(); // 录入成功后瞬间刷新底部的列表！
    } catch (error) {
      message.error(`录入失败: ${error.response?.data?.detail || error.message}`);
    } finally {
      setIsTrainingRule(false);
    }
  };

  // === 实时联动与孤儿图表拦截引擎 ===
  useEffect(() => {
    setDashboards(prevDashboards => {
      let hasChanges = false;
      const nextDashboards = prevDashboards.map(db => {
        let dbChanged = false;
        
        const updatedItems = db.items.map(item => {
          if (!item.source) return item; 
          
          const session = sessions.find(s => s.id === item.source.sessionId);
          // 💡 核心变动：如果源对话被删，不删除图表！而是把它标记为“孤儿快照”
          if (!session) {
            if (!item.isOrphaned) {
              dbChanged = true;
              return { ...item, isSynced: false, isOrphaned: true };
            }
            return item;
          }

          // 如果没有开启实时联动，保持原样
          if (item.isSynced === false) return item; 

          // 正常实时联动同步数据
          const msg = session.messages.find(m => m.id === item.source.msgId);
          if (msg && (item.chartType !== msg.chart_suggestion || item.sql !== msg.sql || JSON.stringify(item.data) !== JSON.stringify(msg.data))) {
            dbChanged = true;
            return { ...item, chartType: msg.chart_suggestion, sql: msg.sql, data: msg.data, isOrphaned: false };
          }
          
          // 如果它之前是孤儿，但源对话奇迹般地回来了（比如刚刚被复活），去掉孤儿标记
          if (item.isOrphaned) {
             dbChanged = true;
             return { ...item, isOrphaned: false };
          }
          return item;
        });

        // 深度比对是否有变化
        if (JSON.stringify(db.items) !== JSON.stringify(updatedItems)) hasChanges = true;
        return { ...db, items: updatedItems };
      });
      return hasChanges ? nextDashboards : prevDashboards;
    });
  }, [sessions]);

  const handleAddKBSubmit = async () => {
    try {
      const values = await addKBForm.validateFields();
      setIsAddingKB(true);
      await axios.post('http://localhost:8080/api/training', { question: values.question, sql: values.sql });
      message.success("手动注入业务知识成功！");
      setIsAddKBModalVisible(false); addKBForm.resetFields(); fetchKBData(); 
    } catch (error) { message.error(`添加失败`); } finally { setIsAddingKB(false); }
  };

  const fetchKBData = async () => {
    setIsLoadingKB(true);
    try {
      const response = await axios.get(`http://localhost:8080/api/training?t=${Date.now()}`);
      setKbData(response.data);
    } catch (error) { message.error(`获取失败: ${error.message}`); } finally { setIsLoadingKB(false); }
  };

  // 调用后端大模型的向量检索
  const handleSearchKB = async (value) => {
    if (!value.trim()) {
      setSearchSqlResults(null); // 清空搜索框时，恢复显示全部列表
      return;
    }
    setIsLoadingKB(true);
    try {
      const res = await axios.get(`http://localhost:8080/api/search_kb?q=${encodeURIComponent(value)}`);
      setSearchSqlResults(res.data.data);
      if (res.data.data.length === 0) message.info("向量库中暂无语义相似的经验");
    } catch (e) {
      message.error("语义检索失败");
    } finally {
      setIsLoadingKB(false);
    }
  };

  const handleDeleteKBItem = async (id) => {
    try { await axios.delete(`http://localhost:8080/api/training/${id}`); fetchKBData(); } catch (error) { message.error(`移除失败`); }
  };

  const handleOpenKBModal = () => { setIsKBModalVisible(true); fetchKBData(); };
  const handleNewChat = () => { const newSession = { id: `session_${Date.now()}`, title: '新对话', messages: [], timestamp: Date.now() }; setSessions([newSession, ...sessions]); setActiveSessionId(newSession.id); setCurrentView('chat'); };
  const updateActiveSession = (newMessages) => { setSessions(prev => prev.map(s => { if (s.id === activeSessionId) { let newTitle = s.title; if (s.title === '新对话' && newMessages.length >= 2) { const firstSys = newMessages.find(m => m.role === 'system' && m.title); if (firstSys) newTitle = firstSys.title; } return { ...s, messages: newMessages, title: newTitle, timestamp: Date.now() }; } return s; })); };
  const handleJumpToChat = (sessionId, msgId) => { setCurrentView('chat'); setActiveSessionId(sessionId); setTargetMsgId(msgId); };
  const handleClearAllSessions = () => { Modal.confirm({ title: '确认清空所有历史对话吗？', okType: 'danger', onOk: () => { const newSession = { id: `session_${Date.now()}`, title: '新对话', messages: [], timestamp: Date.now() }; setSessions([newSession]); setActiveSessionId(newSession.id); setCurrentView('chat'); }}); };
  const handleDeleteSession = (sessionId) => { Modal.confirm({ title: '确认删除？', onOk: () => { const newSessions = sessions.filter(s => s.id !== sessionId); if (newSessions.length === 0) newSessions.push({ id: `session_${Date.now()}`, title: '新对话', messages: [], timestamp: Date.now() }); setSessions(newSessions); if (activeSessionId === sessionId) setActiveSessionId(newSessions[0].id); }}); };
  const handleRenameSession = (session) => { let newName = session.title; Modal.confirm({ title: '重命名', content: <Input defaultValue={session.title} onChange={e => newName = e.target.value} />, onOk: () => { if (newName.trim()) setSessions(prev => prev.map(s => s.id === session.id ? { ...s, title: newName.trim() } : s)); }}); };
  const handleTogglePinSession = (sessionId) => { setSessions(prev => prev.map(s => s.id === sessionId ? { ...s, isPinned: !s.isPinned } : s)); };

  const handleResurrectWidget = (widget) => {
    const newSessionId = `session_${Date.now()}`;
    const newMsgId = Date.now() + 1;

    const questionText = widget.originalQuestion || widget.title || "请分析这个图表的数据";

    // 1. 凭空捏造一个包含图表上下文的“前世对话”
    const newSession = {
      id: newSessionId,
      title: `[恢复] ${widget.title}`,
      timestamp: Date.now(),
      messages: [
        { id: Date.now(), role: 'user', content: questionText },
        { 
          id: newMsgId, 
          role: 'system', 
          title: "数据图表复活成功", 
          message: "我已经为您恢复了该图表的数据和底层 SQL。您可以基于此上下文继续向我追问，或直接对图表进行修改。", 
          sql: widget.sql, 
          data: widget.data, 
          chart_suggestion: widget.chartType,
          actual_model: currentLlm 
        }
      ]
    };

    // 2. 将新对话插入系统
    setSessions([newSession, ...sessions]);

    // 3. 将看板里的这个孤儿图表“重新认亲”，指向这个新对话，并开启实时联动
    setDashboards(prev => prev.map(db => ({
      ...db,
      items: db.items.map(item => item.id === widget.id 
        ? { ...item, isOrphaned: false, isSynced: true, source: { sessionId: newSessionId, msgId: newMsgId } } 
        : item)
    })));

    // 4. 瞬间切回工作区，由于带有上下文，AI 下次生成的 SQL 将完美继承！
    setActiveSessionId(newSessionId);
    setTargetMsgId(newMsgId); // 让页面自动滚到刚复活的图表
    setCurrentView('chat');
    message.success("图表已成功复活！并为您重建了底层 SQL 上下文。");
  };

  const getGroupedMenuItems = () => {
    const now = Date.now(); const pinned = []; const today = []; const recent = []; const older = [];
    sessions.forEach(s => {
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
    if (pinned.length > 0) items.push({ type: 'group', label: '📌 置顶', children: pinned });
    if (today.length > 0) items.push({ type: 'group', label: '今天', children: today });
    if (recent.length > 0) items.push({ type: 'group', label: '最近 7 天', children: recent });
    if (older.length > 0) items.push({ type: 'group', label: '更早', children: older });
    return items;
  };


    // 勾选框变更处理器
  const handleRbacChange = (role, featureKey, isChecked) => {
    setRbacData(prev => {
      const roleKeys = prev[role] || [];
      return {
        ...prev,
        [role]: isChecked ? [...roleKeys, featureKey] : roleKeys.filter(k => k !== featureKey)
      };
    });
  };
  // 智能分离业务知识库数据 (提取 SQL 经验和纯文本业务规则)
  const sqlKnowledge = kbData.filter(item => item.training_data_type === 'sql' || item.question);
  
  // 无视后端错乱的标签，只要是建表/建索引的语句就拦截
  const docKnowledge = kbData.filter(item => {
    const contentStr = (item.content || '').trim().toUpperCase();
    // 只要文本以 CREATE 开头（涵盖 CREATE TABLE, CREATE INDEX, CREATE VIEW）统统过滤
    if (contentStr.startsWith('CREATE ')) return false; 
    
    return item.training_data_type === 'documentation' || (!item.question && item.content);
  });

  // ==================== 动态构建用户下拉菜单 ====================
  const menuItemStyle = { padding: '12px 20px', fontSize: '15px' };
  const userMenuItems = [
    { 
      key: 'role', 
      disabled: true, 
      style: menuItemStyle,
      label: <div style={{ color: '#888', padding: '4px 0' }}>当前角色: <strong style={{color: '#333'}}>{currentUser?.role}</strong></div> 
    },
    { type: 'divider' },
    
    // 独立的数据资产管家权限
    ...(canManageAsset ? [
      { key: 'asset', 
        style: menuItemStyle, 
        icon: <AppstoreAddOutlined style={{ color: '#1677ff', fontSize: '16px' }}/>, 
        label: '数据资产管家', 
        onClick: openAssetManager },
    ] : []),

    // 独立的切换数据库权限
    ...(canManageDB ? [
      { key: 'db', 
        style: menuItemStyle, 
        icon: <ApiOutlined style={{ color: '#52c41a', fontSize: '16px' }}/>, 
        label: currentDb ? '切换连接数据库' : '连接远程数据库', 
        onClick: () => setIsConfigModalVisible(true) },
    ] : []),

    // 有 train_kb 权限才能看知识库
    ...(canTrainKB ? [
      { key: 'kb', 
        style: menuItemStyle, 
        icon: <BookOutlined style={{ color: '#722ed1', fontSize: '16px' }}/>, 
        label: '企业业务知识库', 
        onClick: handleOpenKBModal },
    ] : []),

    // 有 config_llm 权限才能看系统中央控制台
    ...(canConfigLLM ? [
      { 
        key: 'admin_center', 
        style: menuItemStyle,
        icon: <SettingOutlined style={{ color: '#d4380d' }}/>, 
        label: '系统中央控制台', 
        onClick: () => { 
          fetchSystemSettings(); 
          fetchSystemUsers(); 
          setIsLlmModalVisible(true); 
        } 
      },
    ] : []),

    ...((canManageDB || canManageAsset || canTrainKB || canConfigLLM) ? [{ type: 'divider' }] : []),
    
    { key: 'logout', style: menuItemStyle, danger: true, label: '安全退出登录', onClick: handleLogout }
  ];

  if (!currentUser) {
    return (
      <div style={{ height: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#f0f2f5' }}>
        <Card style={{ width: 400, boxShadow: '0 8px 24px rgba(0,0,0,0.05)', borderRadius: 12 }} bodyStyle={{ padding: '32px 24px' }}>
          <div style={{ textAlign: 'center', marginBottom: 32 }}>
            <Title level={3} style={{ color: '#1677ff', margin: 0 }}>小蜂助手</Title>
            <div style={{ color: '#888', marginTop: 8 }}>自然语言驱动的新一代商业智能</div>
          </div>
          <Form form={loginForm} layout="vertical" onFinish={handleLogin}>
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
          {/* 显示当前数据库 */}
          {currentDb && (
            <Tag color="blue" style={{ border: 'none', background: '#e6f4ff', color: '#1677ff', padding: '6px 10px', borderRadius: '6px', fontSize: '13px' }}>
              <DatabaseOutlined style={{ marginRight: 6 }} />
              {currentDb}
            </Tag>
          )}
          
          {/* 整合后的下拉菜单 */}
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
        <Sider width={260} theme="light" style={{ borderRight: '1px solid #f0f0f0', display: currentView === 'chat' ? 'block' : 'none', display: 'flex', flexDirection: 'column' }}>
          <div style={{ padding: '16px' }}>
            <Button type="dashed" block icon={<PlusOutlined />} onClick={handleNewChat} style={{ height: '40px', borderColor: '#1677ff', color: '#1677ff' }}>新建探索</Button>
          </div>
          <div style={{ flex: 1, overflowY: 'auto' }}>
            <Menu mode="inline" selectedKeys={[activeSessionId]} onClick={(e) => setActiveSessionId(e.key)} style={{ borderRight: 'none' }} items={getGroupedMenuItems()} />
          </div>
          <div style={{ padding: '12px 16px', borderTop: '1px solid #f0f0f0' }}>
            <Button type="text" danger block icon={<ClearOutlined />} onClick={handleClearAllSessions} style={{ textAlign: 'left', color: '#ff4d4f' }}>
              清空历史记录
            </Button>
          </div>
        </Sider>

        <Content style={{ padding: '24px', display: 'flex', flexDirection: 'column', background: '#f5f7fa', position: 'relative' }}>
          {currentView === 'chat' ? (
            <MainWorkspace 
              currentDb={currentDb || "未连接数据库"} 
              activeSessionId={activeSessionId}
              messages={activeSession.messages} setMessages={updateActiveSession} 
              dashboards={dashboards} setDashboards={setDashboards}
              targetMsgId={targetMsgId} setTargetMsgId={setTargetMsgId}
              contextLen={contextLen}
              currentUsername={currentUser?.username}
              hideSqlSource={!!currentUser?.hide_sql_source}
            />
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
        title="👋 欢迎使用 小蜂助手" open={isWelcomeModalVisible}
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
        <Form form={configForm} layout="vertical" onFinish={handleConnectRealDB}>
          <div style={{ fontWeight: 'bold', fontSize: 15, marginBottom: 16, borderBottom: '1px solid #eee', paddingBottom: 8 }}>1. 业务数据库直连</div>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item label="数据库引擎" name="db_type" initialValue="mysql" rules={[{ required: true }]}><Select><Select.Option value="mysql">MySQL</Select.Option><Select.Option value="postgresql">PostgreSQL</Select.Option></Select></Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="主机地址" name="host" rules={[{ required: true }]}><Input placeholder="IP或域名" /></Form.Item>
            </Col>
            <Col span={4}>
              <Form.Item label="端口" name="port" initialValue="3306" rules={[{ required: true }]}><Input /></Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}><Form.Item label="用户名" name="username" rules={[{ required: true }]}><Input /></Form.Item></Col>
            <Col span={8}><Form.Item label="密码" name="password" rules={[{ required: true }]}><Input.Password /></Form.Item></Col>
            <Col span={8}><Form.Item label="数据库名" name="database" rules={[{ required: true }]}><Input /></Form.Item></Col>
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

      {/* ==================== 企业业务知识库 (Tabs 布局) ==================== */}
      <Modal 
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><BookOutlined style={{ color: '#1677ff' }} /> 业务知识库与术语字典</div>} 
        open={isKBModalVisible} 
        onCancel={() => setIsKBModalVisible(false)} 
        footer={null} 
        width={900} 
        bodyStyle={{ padding: 0 }} // 去掉原生 padding，让 Tabs 贴边显示
      >
        <Tabs defaultActiveKey="docs" tabBarStyle={{ padding: '0 24px', marginBottom: 0, background: '#fafafa', borderBottom: '1px solid #f0f0f0' }}>
          
          {/* 第一个 Tab：纯文本的业务规则 */}
          <Tabs.TabPane tab={<span>业务规则与术语</span>} key="docs">
            <div style={{ padding: '24px' }}>
              <div style={{ background: '#f5f7fa', padding: '16px', borderRadius: '8px', border: '1px solid #e5e7eb', marginBottom: '20px' }}>
                <div style={{ fontWeight: 600, marginBottom: 8, color: '#333' }}>录入新的业务黑话 / 指标公式</div>
                <p style={{ color: '#888', fontSize: '13px', marginBottom: '12px' }}>
                  例如：“高价值客户的定义是消费大于5000的user”、“status中，1代表待发货，2代表已发货”。
                </p>
                <Input.TextArea 
                  value={ruleText}
                  onChange={e => setRuleText(e.target.value)}
                  placeholder="请输入业务规则，描述越清晰，AI 生成的 SQL 越准确..."
                  autoSize={{ minRows: 2, maxRows: 5 }}
                  style={{ marginBottom: '12px', borderRadius: '6px' }}
                />
                <div style={{ textAlign: 'right' }}>
                  <Button type="primary" onClick={handleAddBusinessRule} loading={isTrainingRule} style={{ background: '#52c41a', borderColor: '#52c41a' }}>
                    让 AI 学习该规则
                  </Button>
                </div>
              </div>
              
              {/* 业务规则表格：积极分页 (pageSize: 4) */}
              <Table 
                dataSource={docKnowledge} 
                rowKey="id" 
                loading={isLoadingKB} 
                pagination={{ pageSize: 2, showSizeChanger: false }} 
                size="small"
                columns={[
                  { title: '规则内容', 
                    dataIndex: 'content', 
                    width: '85%', 
                    render: text => <ExpandableContent text={text} />
                  },
                  { title: '操作', width: '20%', render: (_, r) => (
                    // Vanna 删文档和删 SQL 调用的是同一个 ID 接口，底层完美通用！
                    <Space>
                      {/* 增加编辑按钮 */}
                      <Button type="text" style={{ color: '#1677ff' }} icon={<EditOutlined />} size="small" onClick={() => handleOpenEditKB(r, 'doc')}>编辑</Button>
                      <Popconfirm title="确认删除此规则？" onConfirm={() => handleDeleteKBItem(r.id)}>
                        <Button danger type="text" icon={<DeleteOutlined />} size="small">删除</Button>
                      </Popconfirm>
                    </Space>
                  )}
                ]} 
              />
            </div>
          </Tabs.TabPane>

          {/* 第二个 Tab：标准 SQL 经验库 */}
          <Tabs.TabPane tab={<span>标准 SQL 经验库</span>} key="sqls">
            <div style={{ padding: '24px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px', alignItems: 'center' }}>
                <span style={{ color: '#888', fontSize: '13px' }}>AI 将参考这些高质量的【提问-SQL】对，以提高未来查询准确率。</span>
                <Space>
                  {/* 这里接入大模型的语义搜索 */}
                  <Input.Search 
                    placeholder="语义检索 (如: 统计业绩最好)" 
                    allowClear 
                    onSearch={handleSearchKB} 
                    style={{ width: 280 }} 
                  />
                  <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsAddKBModalVisible(true)}>手动添加</Button>
                </Space>
              </div>
              
              {/* SQL 表格：智能判断当前是否处于搜索模式 */}
              <Table 
                dataSource={searchSqlResults !== null ? searchSqlResults : sqlKnowledge} 
                rowKey="id" 
                loading={isLoadingKB} 
                pagination={{ pageSize: 4, showSizeChanger: false }} 
                size="small"
                columns={[
                  { title: '典型提问', dataIndex: 'question', width: '25%', render: text => <strong style={{fontSize: 13}}>{text}</strong> }, 
                  { 
                    title: '标准 SQL', 
                    dataIndex: 'content', 
                    width: '55%', 
                    // 使用全新的折叠组件渲染
                    render: text => <ExpandableContent text={text} /> 
                  }, 
                  { title: '操作', width: '20%', render: (_, r) => (
                    searchSqlResults !== null ? (
                      <Tooltip title="向量检索模式下只读，请清空搜索框后操作">
                        <Button disabled type="text" icon={<EditOutlined />} size="small">编辑</Button>
                      </Tooltip>
                    ) : (
                      <Space>
                        {/* 增加编辑按钮 */}
                        <Button type="text" style={{ color: '#1677ff' }} icon={<EditOutlined />} size="small" onClick={() => handleOpenEditKB(r, 'sql')}>编辑</Button>
                        <Popconfirm title="确认移除？" onConfirm={() => handleDeleteKBItem(r.id)}>
                          <Button danger type="text" icon={<DeleteOutlined />} size="small">移除</Button>
                        </Popconfirm>
                      </Space>
                    )
                  )}
                ]}
              />
            </div>
          </Tabs.TabPane>

        </Tabs>
      </Modal>
      
      <Modal title="注入业务知识" open={isAddKBModalVisible} onOk={handleAddKBSubmit} confirmLoading={isAddingKB} onCancel={() => { setIsAddKBModalVisible(false); addKBForm.resetFields(); }} width={600}>
        <Form form={addKBForm} layout="vertical"><Form.Item name="question" label="用户提问" rules={[{ required: true }]}><Input /></Form.Item><Form.Item name="sql" label="标准 SQL" rules={[{ required: true }]}><Input.TextArea rows={6} /></Form.Item></Form>
      </Modal>
      <Modal 
        title={editingItem?.type === 'doc' ? "✏️ 编辑业务规则" : "✏️ 编辑经验 SQL"} 
        open={isEditKBModalVisible} 
        onOk={handleEditKBSubmit} 
        confirmLoading={isEditingKB} 
        onCancel={() => setIsEditKBModalVisible(false)} 
        width={700}
        destroyOnClose
      >
        <Form form={editKBForm} layout="vertical">
          {editingItem?.type === 'doc' ? (
            <Form.Item name="content" label="业务规则内容" rules={[{ required: true, message: '内容不能为空' }]}>
              <Input.TextArea rows={12} style={{ fontFamily: 'monospace' }} placeholder="支持 Markdown 格式的业务字典说明" />
            </Form.Item>
          ) : (
            <>
              <Form.Item name="question" label="用户提问" rules={[{ required: true }]}>
                <Input />
              </Form.Item>
              <Form.Item name="sql" label="标准 SQL" rules={[{ required: true }]}>
                <Input.TextArea rows={8} style={{ fontFamily: 'monospace' }} />
              </Form.Item>
            </>
          )}
        </Form>
      </Modal>

      {/* ==================== 数据资产管家 (按需同步) ==================== */}
      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><AppstoreAddOutlined style={{ color: '#1677ff' }} /> 数据资产管家</div>}
        open={isAssetModalVisible}
        onCancel={() => setIsAssetModalVisible(false)}
        width={750}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ color: '#888' }}>已选中 {selectedTables?.length || 0} 张核心表</span>
            <Space>
              <Button onClick={() => setIsAssetModalVisible(false)}>稍后配置</Button>
              <Button type="primary" loading={isTrainingAssets} onClick={handleTrainTables}>
                将勾选的表结构同步给 AI
              </Button>
            </Space>
          </div>
        }
      >
        <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#e6f4ff', padding: '12px', borderRadius: '8px' }}>
          💡 <b>架构提示</b>：全量拉取会导致 AI 陷入混乱并触发 API 超时。请在此处手动勾选您业务中最核心的实体表或视图，AI 将只针对您的勾选进行深度学习。
        </div>

        <div style={{ marginBottom: 16 }}>
          <Input.Search
            placeholder="搜索表名 (如: user) 或业务说明注释..."
            allowClear
            enterButton
            size="large"
            value={assetSearchText}
            onChange={(e) => setAssetSearchText(e.target.value)}
            style={{ width: '100%' }}
          />
        </div>
        
        <Table 
          size="small"
          dataSource={availableTables.filter(t => 
            t.name.toLowerCase().includes(assetSearchText.toLowerCase()) || 
            (t.comment && t.comment.toLowerCase().includes(assetSearchText.toLowerCase()))
          )}
          rowKey="name"
          pagination={{ pageSize: 8 }}
          rowSelection={{
            selectedRowKeys: selectedTables,
            onChange: (newSelectedRowKeys) => setSelectedTables(newSelectedRowKeys),
          }}
          columns={[
            { 
              title: '资产名称 (NAME)', 
              dataIndex: 'name', 
              width: '40%', 
              render: t => <strong style={{ fontFamily: 'monospace', fontSize: '14px' }}>{t}</strong> 
            },
            { 
              title: '资产类型', 
              dataIndex: 'type', 
              width: '20%', 
              render: type => (
                type === 'view' 
                  ? <Tag color="purple">数据视图 (View)</Tag> 
                  : <Tag color="cyan">实体表 (Table)</Tag>
              ) 
            },
            { 
              title: '业务说明 (COMMENT)', 
              dataIndex: 'comment', 
              width: '40%', 
              render: t => <span style={{ color: '#888', fontSize: '13px' }}>{t || '-'}</span> 
            },
          ]}
        />
      </Modal>
      {/* ==================== 中央系统控制台 ==================== */}
      <Modal
        title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><SettingOutlined style={{ color: '#d4380d' }} /> 系统中央控制台 (System Settings)</div>}
        open={isLlmModalVisible} 
        onCancel={() => setIsLlmModalVisible(false)} 
        footer={null} 
        width={800}
        bodyStyle={{ padding: 0 }}
      >
        {/* 左对齐 tabBarStyle={{ textAlign: 'left', width: 140 }}，让文字靠左且固定宽度 */}
        <Tabs defaultActiveKey="users" tabPosition="left" tabBarStyle={{ textAlign: 'left', width: 140 }} style={{ height: 400 }}>
          
          {/* Tab 1: 系统用户池 */}
          <Tabs.TabPane tab={<span><TeamOutlined /> 系统用户池</span>} key="users">
            <div style={{ padding: '16px 24px', height: '100%', overflowY: 'auto' }}>
              
              {/* 优化顶部布局，加入搜索框 */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                <div style={{ color: '#666', fontSize: 13 }}>
                  管理系统实体账号。
                </div>
                <Input.Search 
                  placeholder="搜索用户名..." 
                  allowClear
                  onChange={(e) => setUserSearchText(e.target.value)}
                  style={{ width: 220 }}
                />
              </div>

              <Row gutter={24}>
                <Col span={15}>
                  <Table 
                    size="small" 
                    // 在传递给 dataSource 前，用 filter 进行前端实时内存检索
                    dataSource={systemUsers.filter(u => u.username.toLowerCase().includes(userSearchText.toLowerCase()))} 
                    rowKey="username" 
                    loading={isLoadingUsers}
                    pagination={{ pageSize: 4 }}
                    columns={[
                      { title: '登录名', 
                        dataIndex: 'username', 
                        width: '35%', 
                        ellipsis: true,
                        render: t => (
                          <Popover 
                            title={<span style={{ fontSize: '12px', color: '#888' }}>点击下方文字全选</span>}
                            content={
                              // userSelect: 'all' 点一下就能全选整段文字
                              <span style={{ cursor: 'text', userSelect: 'all', color: '#1677ff', fontWeight: 500, fontFamily: 'monospace', fontSize: '14px' }}>
                                {t}
                              </span>
                            }
                            placement="topLeft"
                            trigger="hover"
                          >
                            <strong style={{ 
                              display: 'block', 
                              overflow: 'hidden', 
                              textOverflow: 'ellipsis', 
                              whiteSpace: 'nowrap',
                              cursor: 'pointer' // 提示用户这里可以交互
                            }}>
                              {t}
                            </strong>
                          </Popover>
                        ) 
                      },
                      { title: '角色分配', 
                        dataIndex: 'role', 
                        width: '40%', 
                        render: (role, record) => (
                        <Select 
                          value={role} 
                          style={{ width: 110 }}
                          onChange={(newRole) => handleRoleChange(record.username, newRole)}
                          disabled={record.username === 'admin'} // 保护初始超级管理员不可降级
                        >
                          <Select.Option value="admin"><span style={{ color: '#cf1322' }}>系统管理员</span></Select.Option>
                          <Select.Option value="workspace_admin"><span style={{ color: '#d46b08' }}>空间管理员</span></Select.Option>
                          <Select.Option value="user"><span style={{ color: '#096dd9' }}>普通业务员</span></Select.Option>
                        </Select>
                      )},
                      {
                        title: 'SQL 源码',
                        dataIndex: 'hide_sql_source',
                        width: '20%',
                        render: (hideSqlSource, record) => (
                          <Switch
                            checked={!hideSqlSource}
                            checkedChildren="可见"
                            unCheckedChildren="隐藏"
                            onChange={(checked) => handleHideSqlChange(record.username, !checked)}
                          />
                        )
                      },
                      // 带有二次确认和 admin 保护机制的删除列
                      { 
                        title: '移除账号', 
                        key: 'action', 
                        width: '20%',
                        render: (_, record) => (
                          <Popconfirm
                            title={`确定要物理删除账号 [${record.username}] 吗？`}
                            description="删除后该用户将立即失去所有系统访问权限，此操作不可逆！"
                            onConfirm={() => handleDeleteUser(record.username)}
                            okText="删除"
                            cancelText="取消"
                            okButtonProps={{ danger: true }}
                            // 如果当前这行是 admin，禁用删除按钮及气泡确认
                            disabled={record.username === 'admin'} 
                          >
                            <Button 
                              danger 
                              type="text" 
                              icon={<DeleteOutlined />} 
                              size="small"
                              disabled={record.username === 'admin'} 
                            >
                              删除
                            </Button>
                          </Popconfirm>
                        )
                      }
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
                      <Form.Item name="hide_sql_source" label="SQL 源码权限" valuePropName="checked" initialValue={false} style={{marginBottom: 16}}>
                        <Switch checkedChildren="隐藏源码" unCheckedChildren="可看源码" />
                      </Form.Item>
                      <Button type="primary" htmlType="submit" size="small" block>创建并入库</Button>
                    </Form>
                  </Card>
                </Col>
              </Row>
            </div>
          </Tabs.TabPane>
          
          {/* Tab 2: 底层模型基座 */}
          <Tabs.TabPane tab={<span><BulbOutlined /> AI 基座配置</span>} key="llm">
            <div style={{ padding: '12px 24px' }}>
              <div style={{ marginBottom: 12, padding: '8px', background: '#e6f4ff', borderRadius: '8px', border: '1px solid #91caff', display: 'flex', alignItems: 'center' }}>
                <span style={{ color: '#0958d9', fontWeight: 500, marginRight: 0 }}>当前生效的 AI 引擎：</span>
                <Tag color="blue" style={{ fontSize: '14px', padding: '2px 8px', margin: 0 }}>
                  {currentLlm || "未配置"}
                </Tag>
              </div>

              <Form form={llmForm} layout="vertical" onFinish={handleSaveSettings} initialValues={{ temperature: 0.1, context_len: 4 }}>
                <Row gutter={16}>
                  <Col span={12}>
                    <Form.Item label="Base URL" name="base_url">
                      <Input placeholder="留空则保持当前配置" />
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item label="Model Name" name="model">
                      <Input placeholder="留空则保持当前配置" />
                    </Form.Item>
                  </Col>
                </Row>
                <Form.Item label="API Key" name="api_key">
                  <Input.Password placeholder="若不修改密钥，请保持此处为空" />
                </Form.Item>
                <Divider />
                <Row gutter={16}>
                  <Col span={12}>
                    <Form.Item label="Temperature (发散度)" name="temperature" tooltip="越低 SQL 越稳定，越高越具创造性 (0.0 - 1.0)">
                      <Input placeholder="默认为0.1" type="number" step="0.1" max="1" min="0" />
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item label="携带历史轮数 (Context)" name="context_len" tooltip="每次对话携带的历史记录数量，越小越省 Token">
                      <Input placeholder="默认为4" type="number" max="20" min="1" />
                    </Form.Item>
                  </Col>
                </Row>
                <Button type="primary" htmlType="submit" block>保存 AI 配置</Button>
              </Form>
            </div>
          </Tabs.TabPane>

          {/* Tab 3: 数据库与安全防线 */}
          <Tabs.TabPane tab={<span><SafetyCertificateOutlined /> 数据安全熔断</span>} key="security">
            <div style={{ padding: '16px 24px' }}>
               <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#e6f4ff', padding: '12px', borderRadius: '8px' }}>
                为防止恶意查询或大模型生成的 SQL 导致底层业务库瘫痪，请设置系统级的物理熔断阈值。
               </div>
               {/* 给这里的表单加上 form 实例和 onFinish 事件 */}
               <Form 
                 form={securityForm} 
                 layout="vertical" 
                 onFinish={handleSaveSettings}
                 initialValues={{ max_limit: 500, timeout: 30 }} 
               >
                 <Form.Item label="单次查询最大返回行数 (Global LIMIT)" name="max_limit" tooltip="系统将在所有大模型生成的 SELECT 语句末尾强制追加此 LIMIT">
                   <Input type="number" suffix="行" />
                 </Form.Item>
                 
                 <Form.Item label="全局查询超时时间 (Timeout)" name="timeout">
                   <Input type="number" suffix="秒" />
                 </Form.Item>
                 
                 <Button type="primary" htmlType="submit">应用安全规则</Button>
               </Form>
            </div>
          </Tabs.TabPane>

          {/* Tab 4: RBAC 权限下发 */}
          <Tabs.TabPane tab={<span><LockOutlined /> 角色权限管控</span>} key="roles">
            <div style={{ padding: '16px 24px' }}>
               <Table 
                 size="small"
                 pagination={false}
                 dataSource={[
                   { key: 'manage_db', action: '切换/挂载业务数据库' },
                   { key: 'manage_asset', action: '数据资产管家 (同步表结构)' },
                   { key: 'train_kb', action: '训练业务规则与知识库' },
                   { key: 'config_llm', action: '修改底层大模型节点' },
                   { key: 'ai_analysis', action: '调用消耗巨大的 AI 深度分析' },
                 ]}
                 columns={[
                   { title: '系统功能操作', dataIndex: 'action', width: '40%' },
                   { title: '系统管理员', dataIndex: 'admin', render: (_, r) => <Checkbox checked={true} disabled /> }, // 超管默认拥有所有权限，禁止取消
                   { title: '空间管理员', dataIndex: 'workspace', render: (_, r) => (
                     <Checkbox 
                       checked={Array.isArray(rbacData?.workspace_admin) && rbacData.workspace_admin.includes(r.key)}
                       onChange={(e) => handleRbacChange('workspace_admin', r.key, e.target.checked)} 
                     />
                   )},
                   { title: '普通业务员', dataIndex: 'user', render: (_, r) => (
                     <Checkbox 
                       checked={Array.isArray(rbacData?.user) && rbacData.user.includes(r.key)}
                       onChange={(e) => handleRbacChange('user', r.key, e.target.checked)} 
                     />
                   )},
                 ]}
               />
               <Button type="primary" style={{ marginTop: 16 }} onClick={() => handleSaveSettings({})}>
                 保存权限树
               </Button>
            </div>
          </Tabs.TabPane>

        </Tabs>
      </Modal>
    </Layout>
  );
}