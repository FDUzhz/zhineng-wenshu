/**
 * 主工作区组件——AI 数据探索的核心交互界面。
 *
 * 负责管理用户与 AI 的完整对话流程：
 * - SSE 流式对话：通过 fetch + ReadableStream 消费后端 /api/ask 的 Server-Sent Events
 * - 动态进度显示：实时展示"正在连接 AI 引擎/读取表结构/生成 SQL/执行查询"等阶段
 * - 深度思考面板：折叠式展示 AI 的思考过程（业务意图→取数步骤→技术映射）
 * - 上下文 Token 仪表盘：估算并可视化当前会话的 Token 占用量
 * - 回答后操作工具栏：重新生成、点赞/点踩、存入知识库、提炼业务规则、AI 深度分析
 * - 图表推送到看板：将当前回答的图表/数据推送到指定看板
 * - 推荐问题系统：AI 根据数据源结构自动生成探索建议
 *
 * SSE 流式协议说明：
 * data: {"type": "progress", "msg": "..."}    -- 阶段进度更新
 * data: {"type": "done", "data": {...}}       -- 最终结果
 * data: {"type": "error", "msg": "..."}       -- 错误信息
 */
import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, Spin, Modal, Checkbox,
  Divider, message, Tag, Space, Tooltip, Progress, Tabs } from 'antd';
import {
  UserOutlined, RobotOutlined, SendOutlined, EditOutlined, SyncOutlined, BookOutlined,
  ReloadOutlined, SaveOutlined, BulbOutlined, StopOutlined, VerifiedOutlined,
  LikeOutlined, DislikeOutlined, LikeFilled, DislikeFilled, CopyOutlined,
  CheckCircleOutlined, RightOutlined, ClockCircleOutlined, CloseCircleOutlined } from '@ant-design/icons';
import axios from 'axios';
import ResultPanel from './ResultPanel';
import ReactMarkdown from 'react-markdown';
import API_BASE from '../config';

/**
 * 深度思考折叠面板组件。
 *
 * 用于展示 AI 生成 SQL 前的思考链（thought_process），
 * 点击标题栏可展开/收起，首次收到思考内容时自动展开。
 *
 * @param {string} thoughtText - AI 思考过程的 Markdown 文本
 */
const DeepThink = ({ thoughtText }) => {
  const [expanded, setExpanded] = useState(false);
  const prevContent = useRef(thoughtText);

  // 首次收到思考内容时自动展开
  useEffect(() => {
    if (thoughtText && !prevContent.current) {
      setExpanded(true);
    }
    prevContent.current = thoughtText;
  }, [thoughtText]);

  const hasContent = !!thoughtText;

  return (
    <div style={{ marginBottom: '12px' }}>
      <div
        onClick={() => setExpanded(!expanded)}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: '6px',
          cursor: 'pointer', userSelect: 'none', color: '#888',
          fontSize: '13px', padding: '4px 8px', borderRadius: '6px',
          background: '#f9f9f9', transition: 'background 0.3s'
        }}
        onMouseEnter={(e) => e.currentTarget.style.background = '#f0f0f0'}
        onMouseLeave={(e) => e.currentTarget.style.background = '#f9f9f9'}
      >
        <RightOutlined style={{ fontSize: '10px', transition: 'transform 0.3s', transform: expanded ? 'rotate(90deg)' : 'rotate(0deg)' }} />
        <span style={{ fontWeight: 500 }}>深度思考</span>
        {!hasContent && <span style={{ fontSize: '12px', color: '#bbb', marginLeft: '6px', fontWeight: 400 }}>点击「AI 深度分析」生成报告</span>}
        {expanded && hasContent && <CheckCircleOutlined style={{ color: '#52c41a', marginLeft: '4px' }} />}
      </div>

      <div
        style={{
          maxHeight: expanded ? '800px' : '0',
          overflowY: 'auto', overflowX: 'hidden',
          transition: 'max-height 0.3s cubic-bezier(0.4, 0, 0.2, 1)',
          opacity: expanded ? 1 : 0
        }}
      >
        <div style={{
          borderLeft: '2px solid #e5e7eb', paddingLeft: '12px',
          marginLeft: '4px', marginTop: '8px', marginBottom: '8px',
          color: '#666', fontSize: '13px', lineHeight: '1.6',
          whiteSpace: 'pre-wrap', fontFamily: 'system-ui'
        }}>
          {hasContent ? thoughtText : (
            <span style={{ color: '#bbb', fontStyle: 'italic' }}>
              AI 深度分析尚未生成，请点击回答下方的「AI 深度分析」按钮生成三部分分析报告（业务意图 → 取数步骤 → 技术映射）。
            </span>
          )}
        </div>
      </div>
    </div>
  );
};

const QUERY_TASK_TEMPLATE = [
  { id: 'connecting', title: '连接会话与数据源' },
  { id: 'understanding', title: '理解问题与上下文' },
  { id: 'retrieving_knowledge', title: '召回表结构与业务规则' },
  { id: 'planning', title: '判断是否需要拆解任务' },
  { id: 'checking_cache', title: '检查缓存与相似经验' },
  { id: 'generating_sql', title: '生成、审查并执行 SQL' },
  { id: 'formatting', title: '整理结果与图表建议' }
];

const STAGE_TASK_MAP = {
  data_source_restore_started: 'connecting',
  data_source_restored: 'connecting',
  data_source_restore_failed: 'connecting',
  data_source_missing: 'connecting',
  query_context_ready: 'understanding',
  context_gate: 'understanding',
  intent_rewritten: 'understanding',
  rules_retrieved: 'retrieving_knowledge',
  ddl_retrieved: 'retrieving_knowledge',
  rag_quality_gate_blocked: 'retrieving_knowledge',
  planning: 'planning',
  planned: 'planning',
  decomposing: 'planning',
  decomposed: 'planning',
  executing: 'generating_sql',
  subtask_done: 'generating_sql',
  summarizing: 'formatting',
  complex_done: 'formatting',
  checking_cache: 'checking_cache',
  exact_sql_cache_checked: 'checking_cache',
  similar_sql_retrieved: 'checking_cache',
  generating_sql: 'generating_sql',
  sql_pipeline_finished: 'generating_sql',
  formatting: 'formatting'
};

const createInitialQueryTasks = () => QUERY_TASK_TEMPLATE.map((task, index) => ({
  ...task,
  index,
  status: index === 0 ? 'running' : 'pending',
  details: index === 0 ? ['正在连接 AI 引擎…'] : []
}));

const resolveTaskId = (stage) => STAGE_TASK_MAP[stage] || stage;

const mergeQueryTaskEvent = (tasks, event) => {
  const taskId = resolveTaskId(event.stage);
  const targetIndex = tasks.findIndex(task => task.id === taskId);
  if (targetIndex < 0) return tasks;

  const status = event.status || (event.type === 'progress' ? 'running' : 'running');
  const msg = event.msg || event.message;

  return tasks.map((task, index) => {
    if (index < targetIndex && task.status !== 'error') {
      return { ...task, status: 'done' };
    }
    if (index === targetIndex) {
      const details = msg && !task.details.includes(msg)
        ? [...task.details.slice(-3), msg]
        : task.details;
      return { ...task, status, details };
    }
    return task;
  });
};

const finishRunningQueryTasks = (tasks, hasError = false) => tasks.map(task => {
  if (task.status === 'running') {
    return { ...task, status: hasError ? 'error' : 'done' };
  }
  return task;
});

const QueryTaskList = ({ tasks = [], compact = false }) => {
  if (!tasks.length) return null;

  const statusIcon = (status) => {
    if (status === 'done') return <CheckCircleOutlined style={{ color: '#52c41a' }} />;
    if (status === 'error') return <CloseCircleOutlined style={{ color: '#ff4d4f' }} />;
    if (status === 'running') return <Spin size="small" />;
    return <ClockCircleOutlined style={{ color: '#bfbfbf' }} />;
  };

  return (
    <div style={{
      width: compact ? '100%' : 520,
      maxWidth: '100%',
      border: '1px solid #e5e7eb',
      background: '#fff',
      borderRadius: 8,
      padding: '10px 12px'
    }}>
      {tasks.map((task) => (
        <div key={task.id} style={{ display: 'grid', gridTemplateColumns: '22px 1fr', columnGap: 8, padding: '6px 0' }}>
          <div style={{ paddingTop: 2 }}>{statusIcon(task.status)}</div>
          <div>
            <div style={{ fontSize: 13, fontWeight: 500, color: task.status === 'pending' ? '#999' : '#333' }}>
              {task.title}
            </div>
            {task.details?.length > 0 && task.status !== 'pending' && (
              <div style={{ marginTop: 3, fontSize: 12, color: '#666', lineHeight: 1.5 }}>
                {task.details[task.details.length - 1]}
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};

const VerificationCard = ({ verification }) => {
  if (!verification?.checks?.length) return null;
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 13, color: '#4b5563', fontWeight: 500 }}>查看核验状态</summary>
      <div style={{ marginTop: 8, display: 'grid', gap: 6 }}>
        {verification.checks.map(check => (
          <div key={check.id} style={{ fontSize: 12, color: check.status === 'warning' ? '#ad6800' : '#3f6600', background: check.status === 'warning' ? '#fffbe6' : '#f6ffed', padding: '6px 8px', borderRadius: 6 }}>
            {check.status === 'warning' ? '⚠' : '✓'} {check.label}：{check.detail}
          </div>
        ))}
      </div>
    </details>
  );
};

const LogicPlanCard = ({ logicPlan }) => {
  if (!logicPlan?.steps?.length) return null;
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 13, color: '#4b5563', fontWeight: 500 }}>查看取数逻辑</summary>
      <div style={{ marginTop: 8, borderLeft: '2px solid #91caff', paddingLeft: 10 }}>
        {logicPlan.steps.map((step, index) => (
          <div key={`${step.id}-${index}`} style={{ fontSize: 12, lineHeight: 1.65, color: '#4b5563', marginBottom: 4 }}>
            <b>{index + 1}. {step.label || step.title || '处理步骤'}</b>：{step.detail}
          </div>
        ))}
      </div>
    </details>
  );
};

const DataPreview = ({ rows = [] }) => {
  if (!rows.length) return <div style={{ fontSize: 12, color: '#999', marginTop: 8 }}>本步骤未返回数据。</div>;
  const columns = Object.keys(rows[0]).slice(0, 8);
  return (
    <div style={{ overflowX: 'auto', marginTop: 8 }}>
      <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 12 }}>
        <thead><tr>{columns.map(col => <th key={col} style={{ textAlign: 'left', padding: 6, background: '#fafafa', borderBottom: '1px solid #eee' }}>{col}</th>)}</tr></thead>
        <tbody>{rows.slice(0, 20).map((row, index) => <tr key={index}>{columns.map(col => <td key={col} style={{ padding: 6, borderBottom: '1px solid #f3f4f6', whiteSpace: 'nowrap' }}>{String(row[col] ?? '-')}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
};

const InFlightAnalysis = ({ stream }) => {
  if (!stream) return null;
  const steps = stream.analysisPlan?.steps || [];
  const results = Object.values(stream.subtasks || {}).sort((a, b) => Number(a.id) - Number(b.id));
  return (
    <div style={{ width: 'min(760px, 100%)', border: '1px solid #bae0ff', background: '#f0f7ff', borderRadius: 10, padding: '12px 14px' }}>
      {steps.length > 0 && <div>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#0958d9' }}>分析计划</div>
        <div style={{ display: 'grid', gap: 5, marginTop: 7 }}>
          {steps.map((step, index) => <div key={step.id ?? index} style={{ fontSize: 12, color: '#4b5563' }}>{index + 1}. <b>{step.title || step.label}</b>{step.detail ? `：${step.detail}` : ''}</div>)}
        </div>
      </div>}
      {stream.dataReady && <div style={{ marginTop: steps.length ? 12 : 0 }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#0958d9' }}>数据已就绪（{stream.dataReady.verification?.row_count ?? stream.dataReady.data?.length ?? 0} 条）</div>
        <DataPreview rows={stream.dataReady.data || []} />
        <LogicPlanCard logicPlan={stream.dataReady.logic_plan} />
        <VerificationCard verification={stream.dataReady.verification} />
      </div>}
      {results.length > 0 && <div style={{ marginTop: steps.length ? 12 : 0 }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#0958d9' }}>中间结果</div>
        {results.map(result => <div key={result.id} style={{ background: '#fff', marginTop: 8, padding: '9px 10px', borderRadius: 8, border: '1px solid #d9f0ff' }}>
          <div style={{ fontSize: 13, fontWeight: 500 }}>{result.status === 'error' ? '⚠' : '✓'} {result.title} <span style={{ fontWeight: 400, color: '#888' }}>· {result.row_count || 0} 条</span></div>
          {result.error ? <div style={{ marginTop: 6, fontSize: 12, color: '#cf1322' }}>该步骤执行失败，系统将如实保留失败状态。</div> : <DataPreview rows={result.data_preview || []} />}
          <LogicPlanCard logicPlan={result.logic_plan} />
          <VerificationCard verification={result.verification} />
        </div>)}
      </div>}
    </div>
  );
};

/**
 * MainWorkspace 主组件。
 *
 * Props:
 * @param {string}          currentDb       - 当前连接的数据库名称
 * @param {string}          activeSessionId - 当前活跃会话 ID
 * @param {Array}           messages        - 当前会话的消息数组
 * @param {Function}        setMessages     - 更新消息数组的回调
 * @param {Array}           dashboards      - 所有看板数据
 * @param {Function}        setDashboards   - 更新看板数据的回调
 * @param {string|null}     targetMsgId     - 需要高亮跳转的目标消息 ID
 * @param {Function}        setTargetMsgId  - 清除高亮目标的回调
 * @param {number}          contextLen      - 携带的历史对话轮数
 * @param {boolean}         canViewSql      - 是否有权查看 SQL
 * @param {boolean}         canEditSql      - 是否有权编辑并重新执行 SQL
 * @param {string}          myLlmId         - 当前使用的 LLM 配置 ID
 * @param {Object}          currentUser     - 当前登录用户信息
 */
export default function MainWorkspace({
  currentDb,
  activeSessionId,
  messages,
  setMessages,
  dashboards = [],
  setDashboards,
  targetMsgId,
  setTargetMsgId,
  contextLen,
  canViewSql,
  canEditSql,
  myLlmId,
  currentUser
}) {
  const getMessageTime = (msg) => {
    const rawTime = msg?.createdAt || msg?.timestamp || msg?.time || msg?.id;
    const parsed = typeof rawTime === 'string' || typeof rawTime === 'number' ? new Date(rawTime).getTime() : NaN;
    return Number.isFinite(parsed) ? parsed : null;
  };

  const formatQuestionTime = (msg) => {
    const time = getMessageTime(msg);
    if (!time) return '';
    return new Date(time).toLocaleString('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit'
    });
  };

  const [dynamicSuggestions, setDynamicSuggestions] = useState([]);
  const [loadingSuggestions, setLoadingSuggestions] = useState(false);
  const [loadingTextMap, setLoadingTextMap] = useState({});

  /**
   * 会话消息为空且已连接数据库时，自动拉取 AI 生成的推荐问题列表。
   * 切换到有消息的会话时清空推荐，防止旧数据残留闪烁。
   */
  useEffect(() => {
    if (messages.length === 0 && currentDb && currentDb !== "未连接数据库") {
      const fetchSuggestions = async () => {
        setLoadingSuggestions(true);
        try {
          const currentTenant = currentUser?.tenant_id || 'default_tenant';
          const res = await axios.get(`${API_BASE}/api/suggestions?llm_id=${myLlmId}&tenant_id=${currentTenant}`);

          let remoteData = [];
          if (Array.isArray(res.data)) {
            remoteData = res.data;
          } else if (res.data && Array.isArray(res.data.data)) {
            remoteData = res.data.data;
          }
          setDynamicSuggestions(remoteData);
        } catch (error) {
          console.error("无法获取动态推荐", error);
          setDynamicSuggestions([]);
        } finally {
          setLoadingSuggestions(false);
        }
      };
      fetchSuggestions();
    } else if (messages.length > 0) {
      setDynamicSuggestions([]);
    }
  }, [messages.length, currentDb, myLlmId, activeSessionId]);

  const [inputValue, setInputValue] = useState('');
  const [ragOffset, setRagOffset] = useState(0);
  const [loadingMap, setLoadingMap] = useState({});
  const [queryTaskMap, setQueryTaskMap] = useState({});
  const [streamAnalysisMap, setStreamAnalysisMap] = useState({});
  const currentLoading = loadingMap[activeSessionId] || false;
  const messagesEndRef = useRef(null);
  const abortControllerRef = useRef(null);

  const [editingMsgId, setEditingMsgId] = useState(null);
  const [editContent, setEditContent] = useState('');

  const [isPushModalVisible, setIsPushModalVisible] = useState(false);
  const [msgToPush, setMsgToPush] = useState(null);
  const [selectedDashboards, setSelectedDashboards] = useState([]);
  const [newDbName, setNewDbName] = useState('');
  const [isDislikeModalVisible, setIsDislikeModalVisible] = useState(false);
  const [dislikeMsgId, setDislikeMsgId] = useState(null);
  const [dislikeReason, setDislikeReason] = useState('');
  const [submittingDislike, setSubmittingDislike] = useState(false);
  const [isRefreshingSugg, setIsRefreshingSugg] = useState(false);

  /**
   * 格式化耗时显示。
   *
   * >= 1 秒显示两位小数秒，< 1 秒显示毫秒。
   *
   * @param {number|null} seconds - 耗时秒数
   * @returns {string} 格式化后的耗时字符串
   */
  const formatElapsedTime = (seconds) => {
    if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '';
    const value = Number(seconds);
    return value >= 1 ? `${value.toFixed(2)}s` : `${Math.round(value * 1000)}ms`;
  };

  // 构建发送给 AI 的上下文文本，包含最近 N 轮对话和最后一条 AI 生成的 SQL
  const recentMessages = messages.slice(-contextLen);
  let activeContextText = '';
  recentMessages.forEach(m => {
    if (m.role === 'user') activeContextText += `用户提问: ${m.content || m.message || ''}\n`;
    else if (m.role === 'system' && m.sql) activeContextText += `AI上一次生成的SQL: ${m.sql}\n`;
  });
  activeContextText += `基于上述上下文，请回答当前最新问题: ${inputValue}`;

  // Token 用量估算（基础文本 + RAG 隐藏偏移量）
  const baseTextTokens = Math.ceil(activeContextText.length * 1.0);
  const estimatedTokens = baseTextTokens + ragOffset;

  const maxTokens = 8000;
  const contextPercent = Math.min(100, Math.round((estimatedTokens / maxTokens) * 100));
  const progressColor = contextPercent > 90 ? '#ff4d4f' : contextPercent > 60 ? '#faad14' : '#52c41a';

  /**
   * 当设置 targetMsgId 时，滚动到目标消息并应用高亮闪烁动画。
   * 高亮背景色在 1 秒后自动消退。
   */
  useEffect(() => {
    if (targetMsgId) {
      setTimeout(() => {
        const el = document.getElementById(`msg-${targetMsgId}`);
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          el.style.transition = 'background-color 0.8s ease';
          el.style.backgroundColor = '#e6f4ff';

          setTimeout(() => {
            el.style.backgroundColor = '';
          }, 1000);
        }
        setTargetMsgId(null);
      }, 100);
    }
  }, [targetMsgId, setTargetMsgId]);

  /**
   * 平滑滚动到消息列表底部。
   *
   * 使用 requestAnimationFrame 实现 Ease-Out 缓动曲线（quartic-out），
   * 动画时长 800ms。若找不到消息容器则回退到 scrollIntoView。
   */
  const scrollToBottom = () => {
    setTimeout(() => {
      const container = document.querySelector('.message-list');

      if (container) {
        const targetScroll = container.scrollHeight - container.clientHeight;
        const startScroll = container.scrollTop;
        const distance = targetScroll - startScroll;

        const duration = 800;
        let startTime = null;

        const animation = (currentTime) => {
          if (startTime === null) startTime = currentTime;
          const timeElapsed = currentTime - startTime;
          const progress = Math.min(timeElapsed / duration, 1);

          // Ease-Out 缓动曲线：起步略快，终点缓慢停下
          const easeProgress = 1 - Math.pow(1 - progress, 4);

          container.scrollTop = startScroll + distance * easeProgress;

          if (timeElapsed < duration) {
            requestAnimationFrame(animation);
          }
        };

        requestAnimationFrame(animation);
      } else {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
      }
    }, 100);
  };

  // 新消息到达时自动滚动到底部（非跳转模式下）
  useEffect(() => {
    if (!targetMsgId) {
      scrollToBottom();
    }
  }, [messages.length]);

  // 独立监听 targetMsgId，确保图表居中显示
  useEffect(() => {
    if (targetMsgId) {
      setTimeout(() => {
        const el = document.getElementById(`msg-${targetMsgId}`);
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          el.style.transition = 'background-color 0.8s ease';
          el.style.backgroundColor = '#e6f4ff';
          setTimeout(() => { el.style.backgroundColor = ''; }, 1000);
        }
        setTargetMsgId(null);
      }, 200);
    }
  }, [targetMsgId]);

  // 切换会话时清零 RAG Token 偏移量
  useEffect(() => {
    setRagOffset(0);
  }, [activeSessionId]);

  /**
   * 发送消息到 AI 并处理 SSE 流式响应。
   *
   * 完整流程：
   * 1. 构造包含历史上下文的消息数组
   * 2. 通过 fetch 发送 POST 到 /api/ask，设置 AbortController 支持取消
   * 3. 使用 ReadableStream + TextDecoder 逐行解析 SSE 事件
   * 4. 根据 event.type 处理 progress / done / error 三种事件
   * 5. done 事件中提取所有结果数据（SQL/数据/图表/思考过程/Token 用量等）并更新消息列表
   * 6. 异常时根据错误类型生成友好的系统消息
   *
   * @param {string}  text            - 发送的文本内容，默认使用 inputValue
   * @param {Array}   historyOverride - 可选的历史覆盖（用于重新编辑发送场景）
   * @param {boolean} isForced        - 是否强制刷新（跳过缓存）
   */
  const handleSend = async (text = null, historyOverride = null, isForced = false) => {
    const query = text || inputValue;
    if (!query.trim()) return;

    const currentHistory = historyOverride !== null ? historyOverride : messages;
    const now = Date.now();
    const newMessages = [...currentHistory, { id: now, role: 'user', content: query, createdAt: now }];

    setMessages(newMessages);
    setInputValue('');

    const reqSessionId = activeSessionId;
    setLoadingMap(prev => ({ ...prev, [reqSessionId]: true }));

    // SSE 动态进度文本
    setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "正在连接 AI 引擎…" }));
    let currentQueryTasks = createInitialQueryTasks();
    let currentAnalysis = { analysisPlan: null, subtasks: {}, dataReady: null };
    setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
    setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: { analysisPlan: null, subtasks: {}, dataReady: null } }));

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    abortControllerRef.current = new AbortController();

    try {
      const recentHistory = currentHistory.slice(-contextLen);
      let sentString = '';
      recentHistory.forEach(m => {
        if (m.role === 'user') sentString += `用户提问: ${m.content || m.message || ''}\n`;
        else if (m.role === 'system' && m.sql) sentString += `AI上一次生成的SQL: ${m.sql}\n`;
      });
      sentString += `基于上述上下文，请回答当前最新问题: ${query}`;

      const sentTextLength = sentString.length;
      const token = localStorage.getItem('accessToken');
      const response = await fetch(`${API_BASE}/api/ask`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'Authorization': `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          query: query,
          db_id: currentDb,
          history: currentHistory,
          llm_id: myLlmId,
          username: currentUser?.username || 'default_user',
          tenant_id: currentUser?.tenant_id || 'default_tenant',
          force_refresh: isForced
        }),
        signal: abortControllerRef.current.signal
      });

      if (!response.ok) {
        let errMsg = `HTTP ${response.status}`;
        try {
          const errJson = await response.json();
          errMsg = errJson.detail || errMsg;
        } catch (_) {}
        throw new Error(errMsg);
      }

      // 逐行解析 SSE 流
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let doneReceived = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          try {
            const event = JSON.parse(line.slice(6));

            if (event.type === 'progress') {
              setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: event.msg }));
              currentQueryTasks = mergeQueryTaskEvent(currentQueryTasks, event);
              setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
            } else if (event.type === 'task') {
              currentQueryTasks = mergeQueryTaskEvent(currentQueryTasks, event);
              setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
              if (event.msg) {
                setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: event.msg }));
              }
            } else if (event.type === 'analysis_plan') {
              const payload = event.data || {};
              const steps = payload.steps || payload.logic_plan?.steps || [];
              currentAnalysis = { ...currentAnalysis, analysisPlan: { ...payload, steps } };
              setStreamAnalysisMap(prev => ({
                ...prev,
                [reqSessionId]: { ...(prev[reqSessionId] || {}), analysisPlan: { ...payload, steps } }
              }));
            } else if (event.type === 'subtask_result') {
              const payload = event.data || {};
              currentAnalysis = { ...currentAnalysis, subtasks: { ...currentAnalysis.subtasks, [payload.id]: payload } };
              setStreamAnalysisMap(prev => ({
                ...prev,
                [reqSessionId]: {
                  ...(prev[reqSessionId] || {}),
                  subtasks: { ...((prev[reqSessionId] || {}).subtasks || {}), [payload.id]: payload }
                }
              }));
            } else if (event.type === 'data_ready') {
              const payload = event.data || {};
              currentAnalysis = { ...currentAnalysis, dataReady: payload };
              setStreamAnalysisMap(prev => ({
                ...prev,
                [reqSessionId]: { ...(prev[reqSessionId] || {}), dataReady: payload }
              }));
            } else if (event.type === 'done') {
              doneReceived = true;
              currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, false);
              setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
              const data = event.data;
              const {
                title,
                message: replyMsg,
                sql,
                data: resultData,
                chart_suggestion,
                suggestions,
                actual_model,
                real_usage,
                total_elapsed_time,
                matched_rules,
                sql_generation_prompt,
                thought_process,
                token_usage,
                sub_results,
                mode,
                logic_plan,
                verification
              } = data;

              // 自动校准 Token 估算系数：真实用量减去文本估算值 = RAG 隐藏开销
              if (real_usage && sentTextLength > 0) {
                const expectedTextTokens = Math.ceil(sentTextLength * 1.0);
                const hiddenRagTokens = Math.max(0, real_usage - expectedTextTokens);
                setRagOffset(hiddenRagTokens);
              }

              const finalMessages = newMessages.map((m, index) =>
                index === newMessages.length - 1 ? { ...m, tokens: token_usage?.user } : m
              );

              setMessages([...finalMessages, {
                id: Date.now() + 1,
                role: 'system',
                title: title,
                message: replyMsg,
                sql: sql,
                data: resultData,
                chart_suggestion: chart_suggestion,
                suggestions: suggestions,
                actual_model: actual_model,
                total_elapsed_time: total_elapsed_time,
                matched_rules: Array.isArray(matched_rules) ? matched_rules : [],
                sql_generation_prompt: sql_generation_prompt || '',
                thought_process: thought_process,
                tokens: token_usage?.ai,
                sub_results: (sub_results || []).map(sub => ({
                  ...sub,
                  logic_plan: currentAnalysis.subtasks[sub.id]?.logic_plan,
                  verification: currentAnalysis.subtasks[sub.id]?.verification
                })),
                mode: mode || 'simple',
                logic_plan: logic_plan,
                verification: verification,
                analysis_plan: currentAnalysis.analysisPlan,
                query_tasks: currentQueryTasks
              }]);
            } else if (event.type === 'error') {
              currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, true);
              setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
              throw new Error(event.msg || '后端执行错误');
            }
          } catch (parseErr) {
            if (parseErr.message && !parseErr.message.includes('JSON')) {
              throw parseErr;
            }
          }
        }
      }

      if (!doneReceived) {
        throw new Error('连接意外中断，未收到完整结果');
      }
    } catch (error) {
      if (error.name === 'AbortError' || axios.isCancel(error)) {
        currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, true);
        setMessages([...newMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: `已手动停止生成。`,
          query_tasks: currentQueryTasks
        }]);
      } else {
        currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, true);
        setMessages([...newMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: `请求失败: ${error.message}`,
          query_tasks: currentQueryTasks
        }]);
      }
    } finally {
      setLoadingMap(prev => ({ ...prev, [reqSessionId]: false }));
      setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: '' }));
      setStreamAnalysisMap(prev => {
        const next = { ...prev };
        delete next[reqSessionId];
        return next;
      });
      setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: [] }));
      abortControllerRef.current = null;
    }
  };

  /**
   * 手动停止正在进行的 AI 生成（通过 AbortController 取消 fetch）。
   */
  const handleStop = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
  };

  /**
   * 提交编辑后的用户消息——截断到该消息之前的历史并重新发送。
   */
  const handleEditSubmit = (msgId) => {
    if (!editContent.trim()) return;
    const msgIndex = messages.findIndex(m => m.id === msgId);
    if (msgIndex === -1) return;

    const newHistory = messages.slice(0, msgIndex);
    setEditingMsgId(null);
    handleSend(editContent, newHistory);
  };

  /**
   * 复制文本到剪贴板（兼容不支持 Clipboard API 的旧浏览器）。
   */
  const handleCopyText = async (text) => {
    const content = String(text || '').trim();
    if (!content) {
      message.warning('没有可复制的内容');
      return;
    }

    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(content);
      } else {
        const textarea = document.createElement('textarea');
        textarea.value = content;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.focus();
        textarea.select();
        document.execCommand('copy');
        document.body.removeChild(textarea);
      }
      message.success('已复制到剪贴板');
    } catch (e) {
      message.error('复制失败，请手动复制');
    }
  };

  /**
   * 以同一用户问题重新生成 AI 回答（强制刷新，跳过缓存）。
   */
  const handleRegenerate = (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex <= 0) return;
    const userMsg = messages[msgIndex - 1];
    if (userMsg.role !== 'user') return;
    const newHistory = messages.slice(0, msgIndex - 1);
    handleSend(userMsg.content, newHistory, true);
  };

  /**
   * 将当前问答对存入向量知识库，作为 Few-Shot 示例提升未来查询准确率。
   */
  const handleSaveToKB = async (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex <= 0) return;
    const userMsg = messages[msgIndex - 1];
    const systemMsg = messages[msgIndex];

    if (!systemMsg.sql) return message.warning("当前回答没有生成 SQL，无法存入知识库！");

    const hide = message.loading('正在将经验写入向量数据库...', 0);
    try {
      await axios.post(`${API_BASE}/api/training`, {
        question: userMsg.content,
        sql: systemMsg.sql
      });
      hide();
      message.success('成功存入业务知识库！');
    } catch (error) {
      hide();
      message.error(`存入失败: ${error.response?.data?.detail || error.message}`);
    }
  };

  /**
   * 调用 AI 对当前查询结果进行深度分析。
   *
   * 支持两种模式：
   * - 简单模式：将 data 字段中前 50 条数据发送给 /api/analyze
   * - 复杂多维度模式：将 sub_results 数组发送给 /api/analyze 进行跨维度整合分析
   */
  const handleAnalyzeData = async (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex === -1) return;
    const systemMsg = messages[msgIndex];
    const userMsg = messages[msgIndex - 1];

    // 复杂多维度模式：将子结果数据合并传给分析接口
    if (systemMsg.mode === 'complex' && systemMsg.sub_results?.length > 0) {
      const analysisQuery = "请结合业务背景，对上方的多维度数据结果进行深度总结与分析。";
      const userMsgId = Date.now();
      const newMessages = [...messages, { id: userMsgId, role: 'user', content: analysisQuery, createdAt: userMsgId }];
      setMessages(newMessages);
      setLoadingMap(prev => ({ ...prev, [activeSessionId]: true }));
      try {
        const response = await axios.post(`${API_BASE}/api/analyze`, {
          query: userMsg.content,
          data: [],
          llm_id: myLlmId,
          sub_results: systemMsg.sub_results
        });
        const finalMessages = newMessages.map(m =>
          m.id === userMsgId ? { ...m, tokens: response.data.token_usage?.user } : m
        );
        setMessages([...finalMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: response.data.insight || response.data.message,
          tokens: response.data.token_usage?.ai
        }]);
      } catch (error) {
        setMessages([...newMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: `AI 数据洞察生成失败: ${error.message}`
        }]);
      } finally {
        setLoadingMap(prev => ({ ...prev, [activeSessionId]: false }));
      }
      return;
    }

    if (!systemMsg.data || systemMsg.data.length === 0) {
      return message.warning("当前没有可供分析的数据！");
    }

    const analysisQuery = "请结合业务背景，对上方的数据结果进行深度总结与分析。";
    const userMsgId = Date.now();
    const newMessages = [...messages, { id: userMsgId, role: 'user', content: analysisQuery, createdAt: userMsgId }];
    setMessages(newMessages);
    setLoadingMap(prev => ({ ...prev, [activeSessionId]: true }));

    try {
      const response = await axios.post(`${API_BASE}/api/analyze`, {
        query: userMsg.content,
        data: systemMsg.data.slice(0, 50),
        llm_id: myLlmId
      });

      const finalMessages = newMessages.map(m =>
        m.id === userMsgId ? { ...m, tokens: response.data.token_usage?.user } : m
      );
      setMessages([...finalMessages, {
        id: Date.now() + 1,
        role: 'system',
        message: response.data.insight || response.data.message,
        tokens: response.data.token_usage?.ai
      }]);
    } catch (error) {
      setMessages([...newMessages, {
        id: Date.now() + 1,
        role: 'system',
        message: `AI 数据洞察生成失败: ${error.message}`
      }]);
    } finally {
      setLoadingMap(prev => ({ ...prev, [activeSessionId]: false }));
    }
  };

  /**
   * 从对话历史中自动提炼可复用的业务规则。
   *
   * 调用后端 /api/extract_rule 接口，LLM 阅读上下文后
   * 自动识别业务术语定义（如"高价值客户"的判定标准），
   * 存入向量库供后续查询检索。
   */
  const handleExtractRule = async (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex === -1) return;

    const historyToAnalyze = messages.slice(0, msgIndex + 1);

    const hide = message.loading('AI 正在深度阅读上下文，提炼业务规则...', 0);
    try {
      const res = await axios.post(`${API_BASE}/api/extract_rule`, {
        history: historyToAnalyze,
        llm_id: myLlmId,
        username: currentUser?.username || 'default_user',
        scope: 'tenant',
        tenant_id: currentUser?.tenant_id || 'default_tenant'
      });
      hide();

      const extractedRules = res.data.rules || [];

      if (extractedRules.length === 0) {
        message.info("上下文中没有检测到明确的业务规则定义。");
      } else {
        Modal.success({
          title: `提炼成功！AI 已独立保存了 ${extractedRules.length} 条业务规则`,
          content: (
            <div style={{ marginTop: '16px', maxHeight: '300px', overflowY: 'auto' }}>
              {extractedRules.map((rule, idx) => (
                <div key={idx} style={{
                  padding: '10px 14px',
                  backgroundColor: '#f6ffed',
                  border: '1px solid #b7eb8f',
                  borderRadius: '6px',
                  marginBottom: '10px',
                  color: '#389e0d'
                }}>
                  <div style={{ fontSize: '13px', display: 'flex', alignItems: 'flex-start' }}>
                    <span>{rule}</span>
                  </div>
                </div>
              ))}
            </div>
          ),
          okText: '知道了',
          width: 500
        });
      }
    } catch (error) {
      hide();
      message.warning(error.response?.data?.detail || "提炼失败，请重试");
    }
  };

  /**
   * SQL 编辑后数据更新回调——同步更新消息中的 sql/data/chart_suggestion。
   */
  const handleDataUpdate = (msgId, newSql, newData, newChartType) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, sql: newSql, data: newData, chart_suggestion: newChartType } : msg
    );
    setMessages(updatedMessages);
  };

  /**
   * 复杂查询子任务数据更新回调。
   */
  const handleSubDataUpdate = (msgId, updatedSubResults) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, sub_results: updatedSubResults } : msg
    );
    setMessages(updatedMessages);
  };

  /**
   * 思考过程文本更新回调（用于流式追加 thought_process）。
   */
  const handleThoughtProcessUpdate = (msgId, text) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, thought_process: text } : msg
    );
    setMessages(updatedMessages);
  };

  /**
   * 图表类型变更回调。
   */
  const handleChartTypeChange = (msgId, newChartType) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, chart_suggestion: newChartType } : msg
    );
    setMessages(updatedMessages);
  };

  /**
   * 处理用户对 AI 回答的反馈（点赞/点踩/取消点踩）。
   *
   * 点赞：系统固化该正确逻辑用于后续优化
   * 点踩：系统即时抹除对应的错误记忆
   * 取消点踩：清除当前回答的负反馈状态，并记录撤销审计
   */
  const handleAnswerFeedback = async (systemMsgId, feedbackType, feedbackReason = '') => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex <= 0) return;

    const systemMsg = messages[msgIndex];
    const userMsg = messages[msgIndex - 1];
    if (!systemMsg || !userMsg || userMsg.role !== 'user') return;

    const isCancelDislike = feedbackType === 'cancel_dislike';
    const updatedMessages = messages.map(msg => {
      if (msg.id !== systemMsgId) return msg;
      return {
        ...msg,
        feedback: isCancelDislike ? null : feedbackType,
        feedback_reason: isCancelDislike ? null : feedbackReason.trim() || msg.feedback_reason
      };
    });
    setMessages(updatedMessages);

    try {
      await axios.post(`${API_BASE}/api/answer_feedback`, {
        username: currentUser?.username || 'default_user',
        query: userMsg.content || userMsg.message || '',
        answer: systemMsg.message || systemMsg.content || '',
        sql: systemMsg.sql || null,
        feedback_type: feedbackType,
        feedback_reason: feedbackReason.trim() || null
      });
      if (feedbackType === 'like') {
        message.success('已点赞！系统将固化该正确逻辑。');
      } else if (isCancelDislike) {
        message.success('已取消点踩。');
      } else {
        message.warning('已记录点踩原因，错误的记忆已被系统即时抹除。');
      }
      return true;
    } catch (error) {
      message.error(error.response?.data?.detail || '反馈提交失败，请稍后重试');
      return false;
    }
  };

  /**
   * 打开点踩原因弹窗。
   */
  const handleOpenDislikeModal = (systemMsgId) => {
    const targetMsg = messages.find(msg => msg.id === systemMsgId);
    if (targetMsg?.feedback === 'dislike') {
      handleAnswerFeedback(systemMsgId, 'cancel_dislike');
      return;
    }

    setDislikeMsgId(systemMsgId);
    setDislikeReason(targetMsg?.feedback_reason || '');
    setIsDislikeModalVisible(true);
  };

  /**
   * 提交点踩反馈与原因。
   */
  const handleSubmitDislike = async () => {
    if (!dislikeMsgId) return;

    setSubmittingDislike(true);
    try {
      const success = await handleAnswerFeedback(dislikeMsgId, 'dislike', dislikeReason);
      if (success) {
        setIsDislikeModalVisible(false);
        setDislikeMsgId(null);
        setDislikeReason('');
      }
    } finally {
      setSubmittingDislike(false);
    }
  };

  /**
   * 打开推送图表到看板的弹窗。
   */
  const handleOpenPushModal = (msg) => {
    setMsgToPush(msg);
    setSelectedDashboards([]);
    setNewDbName('');
    setIsPushModalVisible(true);
  };

  /**
   * 确认将图表推送到选中的看板或新看板。
   *
   * 根据图表类型和数据量自动计算卡片尺寸：
   * - 纯文本/表格：2x1 网格单位
   * - 小数据集（≤6 条）：2x2
   * - 大数据集（>15 条）：4x2
   *
   * 同时记录 originalQuestion 以供后续"复活"图表时恢复用户原问题。
   */
  const handleConfirmPush = () => {
    if (selectedDashboards.length === 0 && !newDbName.trim()) {
      return message.warning("请至少选择一个已有看板，或输入新看板的名称！");
    }

    const isText = msgToPush.chart_suggestion === 'text_only' || msgToPush.chart_suggestion === 'table';
    const dataLength = msgToPush.data ? msgToPush.data.length : 0;

    let widgetW = 6;
    let widgetH = 2;

    if (isText) {
      widgetW = 2;
      widgetH = 1;
    } else {
      if (dataLength > 15) {
        widgetW = 4;
        widgetH = 2;
      } else if (dataLength > 6) {
        widgetW = 2;
        widgetH = 2;
      } else {
        widgetW = 2;
        widgetH = 2;
      }
    }

    let currentSessionId = activeSessionId;
    let chartTitle = msgToPush.title;
    let originalQuestion = "分析看盘图表";

    const msgIndex = messages.findIndex(m => m.id === msgToPush.id);
    if (msgIndex !== -1) {
      for (let i = msgIndex - 1; i >= 0; i--) {
        if (messages[i].role === 'user') {
          originalQuestion = messages[i].content;

          if (!chartTitle) {
            chartTitle = messages[i].content;
          }
          break;
        }
      }
    }

    chartTitle = chartTitle || "数据洞察";

    let updatedDashboards = [...dashboards];
    const newWidgetIdBase = `widget_${Date.now()}_${Math.random().toString(36).substring(2, 6)}`;

    updatedDashboards = updatedDashboards.map(db => {
      if (selectedDashboards.includes(db.id)) {
        const newWidget = {
          id: `${newWidgetIdBase}_${db.id}`,
          title: chartTitle,
          originalQuestion: originalQuestion,
          chartType: msgToPush.chart_suggestion,
          data: msgToPush.data,
          sql: msgToPush.sql,
          isSynced: true,
          source: { sessionId: currentSessionId, msgId: msgToPush.id },
          layout: { i: `${newWidgetIdBase}_${db.id}`, x: (db.items.length * widgetW) % 12, y: Infinity, w: widgetW, h: widgetH }
        };
        return { ...db, items: [...db.items, newWidget] };
      }
      return db;
    });

    if (newDbName.trim()) {
      const newDbId = `db_${Date.now()}`;
      const newWidget = {
        id: `${newWidgetIdBase}_new`,
        title: chartTitle,
        originalQuestion: originalQuestion,
        chartType: msgToPush.chart_suggestion,
        data: msgToPush.data,
        sql: msgToPush.sql,
        isSynced: true,
        source: { sessionId: currentSessionId, msgId: msgToPush.id },
        layout: { i: `${newWidgetIdBase}_new`, x: 0, y: 0, w: widgetW, h: widgetH }
      };
      updatedDashboards.push({ id: newDbId, name: newDbName.trim(), items: [newWidget] });
    }

    setDashboards(updatedDashboards);
    message.success("成功推送到目标看板！");
    setIsPushModalVisible(false);
  };

  /**
   * 强制刷新推荐问题列表——让 AI 重新根据当前数据源结构生成探索建议。
   */
  const handleForceRefreshSuggestions = async () => {
    setIsRefreshingSugg(true);
    try {
      const res = await axios.post(`${API_BASE}/api/refresh_suggestions`, { llm_id: myLlmId });
      // 响应格式: {suggestions: [{icon, title, desc}, ...]}
      const raw = res.data?.suggestions;
      const normalized = Array.isArray(raw) ? raw.map(item => ({
        icon: item.icon || '',
        title: item.title || item.label || item.query || String(item),
        desc: item.desc || item.query || ''
      })) : [];
      setDynamicSuggestions(normalized);
      message.success("AI 已成功为您重新生成专属探索问题！");
    } catch (error) {
      message.error(`生成失败: ${error.response?.data?.detail || error.message}`);
    } finally {
      setIsRefreshingSugg(false);
    }
  };

  return (
    <div className="workspace-container" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <div className="message-list" style={{ flex: 1, overflowY: 'auto', padding: '20px', backgroundColor: '#fff', borderRadius: '12px', boxShadow: '0 2px 12px rgba(0,0,0,0.04)', marginBottom: '20px' }}>
        {messages.length === 0 ? (
          /* 空状态欢迎页——居中展示 Logo、品牌语和推荐问题网格 */
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', minHeight: '85%', padding: '40px 20px' }}>

            {/* 品牌 Logo */}
            <img
              src="/logo.png"
              alt="Logo"
              style={{ width: '80px', height: '80px', marginBottom: '20px', objectFit: 'contain', filter: 'drop-shadow(0 4px 12px rgba(0,0,0,0.08))' }}
              onError={(e) => e.target.style.display = 'none'}
            />
            <h2 style={{ fontSize: '24px', fontWeight: 600, color: '#1f2937', marginBottom: '48px', letterSpacing: '1px' }}>
              今天想探索什么业务数据？
            </h2>

            {/* 推荐问题区域 */}
            <div style={{ width: '100%', maxWidth: '800px' }}>

                {/* 头部：标题 + 刷新按钮 */}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', padding: '0 8px' }}>
                  <div style={{ fontSize: '15px', fontWeight: 600, color: '#333' }}>
                    <BulbOutlined style={{ color: '#faad14', marginRight: 6 }} />
                    探索建议 (Suggestions)
                  </div>

                  <Button
                    type="link"
                    size="small"
                    loading={isRefreshingSugg || loadingSuggestions}
                    onClick={handleForceRefreshSuggestions}
                    icon={<SyncOutlined spin={isRefreshingSugg || loadingSuggestions} />}
                  >
                    {dynamicSuggestions && dynamicSuggestions.length > 0 ? "换一批" : "AI 重新生成"}
                  </Button>
                </div>

                {/* 推荐问题内容渲染 */}
                {loadingSuggestions ? (
                   <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', color: '#888', marginTop: '40px' }}>
                      <Spin size="large" style={{ marginBottom: '16px' }} />
                      <span>AI 正在阅读数据库表结构，为您生成专属推荐问题...</span>
                   </div>
                ) : (!Array.isArray(dynamicSuggestions) || dynamicSuggestions.length === 0) && !isRefreshingSugg ? (
                   <div style={{ padding: '40px', textAlign: 'center', background: '#fafafa', borderRadius: '12px', border: '1px dashed #d9d9d9' }}>
                     <div style={{ color: '#888', marginBottom: 16 }}>暂无推荐问题，可能是底层 AI 尚未准备好</div>
                     <Button type="primary" onClick={handleForceRefreshSuggestions} loading={isRefreshingSugg}>
                       立即让 AI 生成推荐
                     </Button>
                   </div>
                ) : (
                   <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '16px' }}>
                     {dynamicSuggestions.map((item, idx) => (
                       <div
                         key={idx}
                         onClick={() => handleSend(item.desc || item)}
                         style={{
                           padding: '18px 24px', background: '#fff', border: '1px solid #e5e7eb', borderRadius: '12px', cursor: 'pointer', transition: 'all 0.2s', display: 'flex', flexDirection: 'column', justifyContent: 'center'
                         }}
                         onMouseEnter={e => { e.currentTarget.style.borderColor = '#1677ff'; e.currentTarget.style.boxShadow = '0 6px 16px rgba(22,119,255,0.08)'; e.currentTarget.style.transform = 'translateY(-2px)'; }}
                         onMouseLeave={e => { e.currentTarget.style.borderColor = '#e5e7eb'; e.currentTarget.style.boxShadow = 'none'; e.currentTarget.style.transform = 'translateY(0)'; }}
                       >
                         <div style={{ fontWeight: 600, color: '#333', marginBottom: '8px', fontSize: '15px' }}>
                           <span style={{ marginRight: '8px', fontSize: '18px' }}>{item.icon || '💡'}</span>
                           {item.title || item}
                         </div>
                         {item.desc && (
                           <div style={{ fontSize: '13px', color: '#666', lineHeight: '1.6' }}>
                             {item.desc}
                           </div>
                         )}
                       </div>
                     ))}
                   </div>
                )}
            </div>
          </div>
        ) : (
          messages.map((item, index) => {
            const isTextOnly = item.chart_suggestion === 'text_only' || item.chart_suggestion === 'table';
            const questionTime = item.role === 'user' ? formatQuestionTime(item) : '';
            return (
              <div key={item.id || index} id={`msg-${item.id}`} className={`message-wrapper ${item.role}`} style={{ display: 'flex', marginBottom: '24px', flexDirection: item.role === 'user' ? 'row-reverse' : 'row' }}>
                <div className="avatar" style={{ width: '40px', height: '40px', borderRadius: '50%', backgroundColor: item.role === 'user' ? '#1677ff' : '#52c41a', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '20px', flexShrink: 0, margin: item.role === 'user' ? '0 0 0 16px' : '0 16px 0 0' }}>
                  {item.role === 'user' ? <UserOutlined /> : <RobotOutlined />}
                </div>

                <div className="message-content" style={{ maxWidth: '80%', display: 'flex', flexDirection: 'column', alignItems: item.role === 'user' ? 'flex-end' : 'flex-start' }}>

                  <div style={{
                    position: 'relative',
                    backgroundColor: item.role === 'user' ? '#1677ff' : '#f5f7fa',
                    color: item.role === 'user' ? '#fff' : '#333',
                    padding: item.tokens !== undefined ? '12px 16px 24px 16px' : '12px 16px',
                    borderRadius: '12px',
                    borderTopRightRadius: item.role === 'user' ? '2px' : '12px',
                    borderTopLeftRadius: item.role === 'user' ? '12px' : '2px',
                    fontSize: '15px',
                    lineHeight: '1.6',
                    boxShadow: '0 2px 6px rgba(0,0,0,0.05)'
                  }}>
                    {item.role === 'user' ? (
                      editingMsgId === item.id ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', minWidth: '300px' }}>
                          <Input.TextArea
                            value={editContent}
                            onChange={e => setEditContent(e.target.value)}
                            autoSize={{ minRows: 1, maxRows: 5 }}
                            style={{ color: '#333', borderRadius: '6px' }}
                          />
                          <Space style={{ alignSelf: 'flex-end' }}>
                            <Button size="small" onClick={() => setEditingMsgId(null)}>取消</Button>
                            <Button size="small" type="primary" onClick={() => handleEditSubmit(item.id)}>重新发送</Button>
                          </Space>
                        </div>
                      ) : (
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <span>{item.message || item.content}</span>
                        </div>
                      )
                    ) : (
                      <div className="markdown-body" style={{ fontSize: '15px', lineHeight: '1.6', color: '#333' }}>
                        <ReactMarkdown>
                          {item.message || item.content}
                        </ReactMarkdown>
                        {item.mode === 'complex' && <LogicPlanCard logicPlan={item.analysis_plan} />}
                        <LogicPlanCard logicPlan={item.logic_plan} />
                        <VerificationCard verification={item.verification} />
                        {item.query_tasks?.length > 0 && (
                          <div style={{ marginTop: 12 }}>
                            <QueryTaskList tasks={item.query_tasks} compact />
                          </div>
                        )}
                      </div>
                    )}

                    {/* Token 用量角标 */}
                    {item.tokens !== undefined && (
                      <div style={{
                        position: 'absolute',
                        bottom: '4px',
                        right: '8px',
                        fontSize: '11px',
                        color: item.role === 'user' ? 'rgba(255,255,255,0.65)' : '#a3a3a3',
                        userSelect: 'none',
                        pointerEvents: 'none',
                        fontFamily: 'Consolas, Monaco, monospace'
                      }}>
                        {item.tokens} tokens
                      </div>
                    )}
                  </div>

                  {item.role === 'user' && questionTime && (
                    <div style={{ marginTop: '6px', color: '#999', fontSize: '12px', lineHeight: 1.4 }}>
                      {questionTime}
                    </div>
                  )}

                  {item.role === 'user' && editingMsgId !== item.id && (
                    <div style={{ width: '100%', display: 'flex', justifyContent: 'flex-end', marginTop: '8px', gap: '8px' }}>
                      <Button
                        type="text"
                        size="small"
                        icon={<CopyOutlined />}
                        onClick={() => handleCopyText(item.message || item.content)}
                        style={{ color: '#888', fontSize: '13px' }}
                      >
                        复制
                      </Button>
                      <Button
                        type="text"
                        size="small"
                        icon={<EditOutlined />}
                        onClick={() => {
                          setEditingMsgId(item.id);
                          setEditContent(item.message || item.content);
                        }}
                        style={{ color: '#888', fontSize: '13px' }}
                      >
                        重新编辑
                      </Button>
                    </div>
                  )}

                  {(item.sql || Array.isArray(item.data)) && (
                    <div style={{ marginTop: '12px', width: '100%', minWidth: '600px' }}>
                      <ResultPanel
                        sql={item.sql}
                        data={item.data}
                        chartType={isTextOnly ? 'table' : item.chart_suggestion}
                        canViewSql={canViewSql}
                        canEditSql={canEditSql}
                        onDataUpdate={(newSql, newData, newChartType) => handleDataUpdate(item.id, newSql, newData, newChartType)}
                        onChartTypeChange={(newType) => handleChartTypeChange(item.id, newType)}
                        onPush={() => handleOpenPushModal(item)}
                        msgId={item.id}
                      />
                    </div>
                  )}

                  {/* 复杂问题多子结果渲染 */}
                  {(item.mode === 'complex' || item.sub_results?.length > 0) && (
                    <div style={{ marginTop: '16px', width: '100%', overflow: 'hidden' }}>
                      <div style={{ marginBottom: 8, fontSize: 13, color: '#888' }}>
                        📊 多维度分析结果（共 {item.sub_results.length} 个维度）
                      </div>
                      <Tabs
                        defaultActiveKey={String(item.sub_results[0].id)}
                        items={item.sub_results.map((sub) => ({
                          key: String(sub.id),
                          label: (
                            <span style={{ fontWeight: 500 }}>
                              {sub.title || `维度 ${sub.id}`}
                              {sub.error && (
                                <span style={{ color: '#ff4d4f', marginLeft: 6, fontSize: 12 }}>
                                  ⚠
                                </span>
                              )}
                            </span>
                          ),
                          children: sub.error ? (
                            <div style={{ padding: '16px' }}>
                              <Tabs
                                items={[
                                  {
                                    key: 'error',
                                    label: <span style={{ fontWeight: 500 }}>⚠ 异常明细</span>,
                                    children: (
                                      <div style={{ padding: '16px 0' }}>
                                        <div style={{ fontSize: 15, color: '#ff4d4f', marginBottom: 12 }}>查询执行失败</div>
                                        <div style={{ fontSize: 13, color: '#666', lineHeight: 1.8, whiteSpace: 'pre-wrap', background: '#fff2f0', padding: 12, borderRadius: 8, border: '1px solid #ffccc7' }}>
                                          {sub.error}
                                        </div>
                                      </div>
                                    ),
                                  },
                                  canViewSql && {
                                    key: 'sql',
                                    label: <span style={{ fontWeight: 500 }}>SQL 源码</span>,
                                    children: (
                                      <div style={{ padding: '16px 0' }}>
                                        <div style={{ fontSize: 13, color: '#666', marginBottom: 8 }}>本轮执行使用的 SQL：</div>
                                        <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 8, fontSize: 13, lineHeight: 1.6, overflowX: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all', margin: 0, border: '1px solid #e8e8e8' }}>
                                          {sub.sql || '（无 SQL 生成）'}
                                        </pre>
                                      </div>
                                    ),
                                  },
                                ].filter(Boolean)}
                              />
                            </div>
                          ) : (
                            <div>
                            <ResultPanel
                              sql={sub.sql}
                              data={sub.data || []}
                              chartType={sub.chart_suggestion === 'table' || !sub.chart_suggestion ? 'table' : sub.chart_suggestion}
                              canViewSql={canViewSql}
                              canEditSql={canEditSql}
                              onDataUpdate={(newSql, newData, newChartType) => {
                                const updatedSubResults = item.sub_results.map(sr =>
                                  sr.id === sub.id ? { ...sr, sql: newSql, data: newData, chart_suggestion: newChartType } : sr
                                );
                                handleSubDataUpdate(item.id, updatedSubResults);
                              }}
                              onChartTypeChange={(newType) => {
                                const updatedSubResults = item.sub_results.map(sr =>
                                  sr.id === sub.id ? { ...sr, chart_suggestion: newType } : sr
                                );
                                handleSubDataUpdate(item.id, updatedSubResults);
                              }}
                              onPush={() => handleOpenPushModal({
                                ...item,
                                title: sub.title || item.title,
                                sql: sub.sql,
                                data: sub.data,
                                chart_suggestion: sub.chart_suggestion,
                              })}
                              msgId={`${item.id}-sub-${sub.id}`}
                            />
                            <LogicPlanCard logicPlan={sub.logic_plan} />
                            <VerificationCard verification={sub.verification} />
                            </div>
                          ),
                        }))}
                        style={{ background: '#fff', borderRadius: 8 }}
                      />
                    </div>
                  )}

                  {item.role === 'system' && canViewSql && (
                    <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '12px', marginTop: '12px' }}>
                      {item.mode === 'complex' ? (
                        <>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                            <div style={{ fontSize: '12px', color: '#888', lineHeight: '1.6' }}>
                              各子任务独立召回业务规则与术语，请在下方各维度标签页中查看
                            </div>
                          </div>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给 SQL 生成模型的 Prompt</div>
                            <div style={{ fontSize: '12px', color: '#888', lineHeight: '1.6' }}>
                              各子任务独立拼接 Prompt，请在下方各维度标签页中查看
                            </div>
                          </div>
                        </>
                      ) : (
                        <>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '140px', overflowY: 'auto' }}>
                              {Array.isArray(item.matched_rules) && item.matched_rules.length > 0
                                ? item.matched_rules.join('\n')
                                : '本次未命中业务规则'}
                            </div>
                          </div>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给 SQL 生成模型的 Prompt</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '220px', overflowY: 'auto' }}>
                              {item.sql_generation_prompt || '本次无 SQL 生成 Prompt'}
                            </div>
                          </div>
                        </>
                      )}

                      {/* 操作按钮栏 + 模型防伪标签 */}
                      <div style={{ display: 'flex', gap: '16px', justifyContent: 'space-between', alignItems: 'center', borderTop: '1px dashed #e5e7eb', paddingTop: '10px' }}>

                        {/* 左侧：操作按钮组 */}
                        <div style={{ display: 'flex', gap: '16px' }}>
                          <Tooltip title="对图表或数据不满意？换个姿势重新生成">
                            <Button type="text" size="small" icon={<ReloadOutlined />} onClick={() => handleRegenerate(item.id)} style={{ color: '#888', fontSize: '13px' }}>
                              重新回答
                            </Button>
                          </Tooltip>

                          <Tooltip title="点赞这条回答，帮助 AI 学到您的偏好">
                            <Button
                              type="text"
                              size="small"
                              icon={item.feedback === 'like' ? <LikeFilled /> : <LikeOutlined />}
                              onClick={() => handleAnswerFeedback(item.id, 'like')}
                              style={{ color: item.feedback === 'like' ? '#52c41a' : '#888', fontSize: '13px' }}
                            >
                              点赞
                            </Button>
                          </Tooltip>

                          <Tooltip title={item.feedback === 'dislike' ? '取消这次点踩' : '点踩这条回答，帮助 AI 避免类似问题'}>
                            <Button
                              type="text"
                              size="small"
                              icon={item.feedback === 'dislike' ? <DislikeFilled /> : <DislikeOutlined />}
                              onClick={() => handleOpenDislikeModal(item.id)}
                              style={{ color: item.feedback === 'dislike' ? '#ff4d4f' : '#888', fontSize: '13px' }}
                            >
                              {item.feedback === 'dislike' ? '取消点踩' : '点踩'}
                            </Button>
                          </Tooltip>

                          {item.sql && (
                            <Tooltip title="将此问答对加入 Vanna 向量库，提升未来查询准确率">
                              <Button type="text" size="small" icon={<SaveOutlined />} onClick={() => handleSaveToKB(item.id)} style={{ color: '#52c41a', fontSize: '13px' }}>
                                存入知识库
                              </Button>
                            </Tooltip>
                          )}

                          <Tooltip title="AI 将自动总结这段对话中的业务规则（如活跃/高价值定义）并永久存入系统字典">
                            <Button type="text" size="small" icon={<BookOutlined />} onClick={() => handleExtractRule(item.id)} style={{ color: '#722ed1', fontSize: '13px' }}>
                              提炼业务规则
                            </Button>
                          </Tooltip>

                          {(item.data && item.data.length > 0 || (item.mode === 'complex' && item.sub_results?.length > 0)) && (
                            <Tooltip title="让 AI 深度分析这份数据，提取业务洞察">
                              <Button type="text" size="small" icon={<BulbOutlined />} onClick={() => handleAnalyzeData(item.id)} disabled={currentLoading} style={{ color: '#fa8c16', fontSize: '13px' }}>
                                AI 深度分析
                              </Button>
                            </Tooltip>
                          )}
                        </div>

                        {/* 右侧：模型防伪标签 + 总耗时 */}
                        {item.actual_model && (
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                            <Tooltip title="此名称由 AI 提供商服务器真实返回，不可篡改">
                              <Tag
                                color="cyan"
                                style={{ border: 'none', background: '#e6fffc', color: '#08979c', fontSize: '12px', borderRadius: '4px', margin: 0 }}
                              >
                                <VerifiedOutlined style={{ marginRight: '4px' }} />
                                {item.actual_model}
                              </Tag>
                            </Tooltip>

                            {item.total_elapsed_time !== undefined && item.total_elapsed_time !== null && (
                              <Tooltip title="从请求进入到答案返回的总耗时">
                                <Tag
                                  color="geekblue"
                                  style={{ border: 'none', background: '#f0f5ff', color: '#2f54eb', fontSize: '12px', borderRadius: '4px', margin: 0 }}
                                >
                                  总耗时 {formatElapsedTime(item.total_elapsed_time)}
                                </Tag>
                              </Tooltip>
                            )}
                          </div>
                        )}

                      </div>
                    </div>
                  )}

                  {item.suggestions && item.suggestions.length > 0 && (
                    <div style={{ marginTop: '12px', display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                      <span style={{ color: '#888', fontSize: '13px', lineHeight: '24px' }}>猜你想问：</span>
                      {item.suggestions.map((sug, i) => (
                        <Tag
                          key={i}
                          color="blue"
                          style={{ cursor: 'pointer', padding: '4px 10px', borderRadius: '12px' }}
                          onClick={() => handleSend(sug)}
                        >
                          {sug}
                        </Tag>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })
        )}
        {currentLoading && (
          <div style={{ display: 'flex', marginBottom: '24px' }}>
             <div style={{ width: '40px', height: '40px', borderRadius: '50%', backgroundColor: '#52c41a', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '20px', flexShrink: 0, marginRight: '16px' }}>
                <RobotOutlined />
             </div>
             <div style={{ padding: '12px 16px', borderRadius: '12px', backgroundColor: '#f5f7fa', display: 'flex', flexDirection: 'column', gap: 10 }}>
               <div style={{ display: 'flex', alignItems: 'center' }}>
                 <Spin size="small" style={{ marginRight: 8 }} />
                 <span style={{ color: '#666' }}>{loadingTextMap[activeSessionId] || "AI 正在思考中..."}</span>
               </div>
               <InFlightAnalysis stream={streamAnalysisMap[activeSessionId]} />
               <QueryTaskList tasks={queryTaskMap[activeSessionId] || []} />
             </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="input-area" style={{ backgroundColor: '#fff', padding: '16px 20px', borderRadius: '16px', boxShadow: '0 -4px 20px rgba(0,0,0,0.06)', margin: '0 20px 20px 20px', border: '1px solid #e5e7eb' }}>

        {/* 垂直堆叠布局：输入框 + 底部工具栏 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>

          {/* 无边框输入框，随内容向上撑开 */}
          <Input.TextArea
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onPressEnter={(e) => {
              if (!e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            placeholder={`在 [${currentDb}] 数据库中提问，例如：分析上个月的各省份销售额趋势（按 Shift+Enter 换行）`}
            autoSize={{ minRows: 1, maxRows: 5 }}
            style={{
              borderRadius: 0,
              padding: 0,
              fontSize: '15px',
              border: 'none',
              boxShadow: 'none',
              resize: 'none',
              backgroundColor: 'transparent'
            }}
            disabled={currentLoading}
          />

          {/* 底部工具栏：Token 仪表盘 + 发送按钮 */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>

            {/* 左侧：Token 用量胶囊仪表盘 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
              <Tooltip
                title={
                  <div>
                    <div><strong>活跃上下文占用:</strong> 约 {estimatedTokens} / {maxTokens} Tokens</div>
                    <div style={{ fontSize: '12px', color: '#ccc', marginTop: '4px' }}>* 为防超载，系统仅携带最近 {contextLen} 条对话记忆</div>
                  </div>
                }
                placement="topLeft"
              >
                <div style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '8px', padding: '4px 10px', background: '#f5f7fa', borderRadius: '20px', border: '1px solid #f0f0f0' }}>
                  <Progress
                    type="dashboard"
                    percent={contextPercent}
                    size={20}
                    strokeColor={progressColor}
                    strokeWidth={16}
                    format={() => ''}
                    style={{ margin: 0 }}
                  />
                  <span style={{ fontSize: '13px', color: '#666', fontWeight: 500, fontFamily: 'monospace' }}>
                    {contextPercent}%
                  </span>
                </div>
              </Tooltip>
            </div>

            {/* 右侧：发送/停止按钮 */}
            <div style={{ display: 'flex', gap: '12px' }}>
              {currentLoading ? (
                <Button
                  danger
                  type="primary"
                  icon={<StopOutlined />}
                  onClick={handleStop}
                  style={{ borderRadius: '20px', padding: '0 20px', fontSize: '14px', background: '#ff4d4f' }}
                >
                  停止生成
                </Button>
              ) : (
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={() => handleSend()}
                  disabled={!inputValue.trim()}
                  style={{ borderRadius: '20px', padding: '0 20px', fontSize: '14px', background: inputValue.trim() ? '#1677ff' : '#d9d9d9', border: 'none' }}
                >
                  发送
                </Button>
              )}
            </div>
          </div>

        </div>
      </div>

      <Modal
        title="请补充点踩原因"
        open={isDislikeModalVisible}
        onOk={handleSubmitDislike}
        onCancel={() => {
          setIsDislikeModalVisible(false);
          setDislikeMsgId(null);
          setDislikeReason('');
        }}
        okText="提交反馈"
        cancelText="取消"
        confirmLoading={submittingDislike}
        destroyOnClose
      >
        <div style={{ padding: '8px 0' }}>
          <Input.TextArea
            value={dislikeReason}
            onChange={(e) => setDislikeReason(e.target.value)}
            placeholder="例如：SQL 条件不对、指标口径错误、结果解释不准确、图表不合适..."
            autoSize={{ minRows: 4, maxRows: 8 }}
            maxLength={500}
            showCount
          />
        </div>
      </Modal>

      <Modal
        title="将图表推送到数据看板"
        open={isPushModalVisible}
        onOk={handleConfirmPush}
        onCancel={() => setIsPushModalVisible(false)}
        okText="确认推送"
        cancelText="取消"
        width={480}
        destroyOnClose
      >
        <div style={{ padding: '10px 0' }}>
          <h4>1. 选择要追加的现有看板 (可多选)</h4>
          {dashboards.length > 0 ? (
            <Checkbox.Group
              style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '8px' }}
              value={selectedDashboards}
              onChange={setSelectedDashboards}
            >
              {dashboards.map(db => (
                <Checkbox key={db.id} value={db.id}>
                  {db.name} <span style={{ color: '#888', fontSize: '12px' }}>({db.items.length} 个图表)</span>
                </Checkbox>
              ))}
            </Checkbox.Group>
          ) : (
            <span style={{ color: '#888' }}>暂无已有看板</span>
          )}

          <Divider style={{ margin: '20px 0' }}>或者</Divider>

          <h4>2. 创建一个新看板并存入</h4>
          <Input
            placeholder="输入新看板的名称 (如：Q3 华东区销售大盘)"
            value={newDbName}
            onChange={e => setNewDbName(e.target.value)}
            onPressEnter={handleConfirmPush}
          />
        </div>
      </Modal>

    </div>
  );
}
