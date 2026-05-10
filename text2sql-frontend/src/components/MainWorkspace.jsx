import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, Spin, Modal, Checkbox,
  Divider, message, Tag, Space, Tooltip, Progress, Tabs } from 'antd';
import { 
  UserOutlined, RobotOutlined, SendOutlined, EditOutlined, SyncOutlined, BookOutlined,
  ReloadOutlined, SaveOutlined, BulbOutlined, StopOutlined, VerifiedOutlined,
  LikeOutlined, DislikeOutlined, LikeFilled, DislikeFilled, CopyOutlined,
  CheckCircleOutlined, RightOutlined } from '@ant-design/icons';
import axios from 'axios';
import ResultPanel from './ResultPanel';
import ReactMarkdown from 'react-markdown';
import API_BASE from '../config';

const DeepThink = ({ thoughtText }) => {
  const [expanded, setExpanded] = useState(false);
  const prevContent = useRef(thoughtText);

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
  const [dynamicSuggestions, setDynamicSuggestions] = useState([]);
  const [loadingSuggestions, setLoadingSuggestions] = useState(false);
  const [loadingTextMap, setLoadingTextMap] = useState({});

  useEffect(() => {
    if (messages.length === 0 && currentDb && currentDb !== "未连接数据库") {
      const fetchSuggestions = async () => {
        setLoadingSuggestions(true);
        try {
          const currentTenant = currentUser?.tenant_id || 'default_tenant';
          const res = await axios.get(`${API_BASE}/api/suggestions?llm_id=${myLlmId}&tenant_id=${currentTenant}`);
          
          // 兼容后端返回 `{ status: "success", data: [...] }` 或直接返回数组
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
      // 切到有消息的会话时，主动清空推荐，防止切回新会话时出现旧数据残留闪烁
      setDynamicSuggestions([]);
    }
  }, [messages.length, currentDb, myLlmId, activeSessionId]);

  const [inputValue, setInputValue] = useState('');
  const [ragOffset, setRagOffset] = useState(0);
  const [loadingMap, setLoadingMap] = useState({});
  const currentLoading = loadingMap[activeSessionId] || false;
  const messagesEndRef = useRef(null);
  const abortControllerRef = useRef(null);

  const [editingMsgId, setEditingMsgId] = useState(null);
  const [editContent, setEditContent] = useState('');

  const [isPushModalVisible, setIsPushModalVisible] = useState(false);
  const [msgToPush, setMsgToPush] = useState(null);
  const [selectedDashboards, setSelectedDashboards] = useState([]);
  const [newDbName, setNewDbName] = useState('');
  const [isRefreshingSugg, setIsRefreshingSugg] = useState(false);

  const formatElapsedTime = (seconds) => {
    if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '';
    const value = Number(seconds);
    return value >= 1 ? `${value.toFixed(2)}s` : `${Math.round(value * 1000)}ms`;
  };

  const recentMessages = messages.slice(-contextLen);
  let activeContextText = '';
  recentMessages.forEach(m => {
    if (m.role === 'user') activeContextText += `用户提问: ${m.content || m.message || ''}\n`;
    else if (m.role === 'system' && m.sql) activeContextText += `AI上一次生成的SQL: ${m.sql}\n`;
  });
  activeContextText += `基于上述上下文，请回答当前最新问题: ${inputValue}`;

  // 使用系统自学习的系数进行乘法运算
  const baseTextTokens = Math.ceil(activeContextText.length * 1.0); 
  const estimatedTokens = baseTextTokens + ragOffset; 
  
  const maxTokens = 8000; 
  const contextPercent = Math.min(100, Math.round((estimatedTokens / maxTokens) * 100));
  const progressColor = contextPercent > 90 ? '#ff4d4f' : contextPercent > 60 ? '#faad14' : '#52c41a';

  useEffect(() => {
    if (targetMsgId) {
      setTimeout(() => {
        const el = document.getElementById(`msg-${targetMsgId}`);
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          // 加上过渡动画
          el.style.transition = 'background-color 0.8s ease';
          // 设置高亮蓝
          el.style.backgroundColor = '#e6f4ff'; 
          
          // 1 秒后，直接清空行内样式，让它完美回退到 CSS 默认状态
          setTimeout(() => {
            el.style.backgroundColor = ''; 
          }, 1000);
        }
        setTargetMsgId(null); 
      }, 100);
    }
  }, [targetMsgId, setTargetMsgId]);

  const scrollToBottom = () => {
    setTimeout(() => {
      // 获取包裹聊天气泡的那个滚动容器
      const container = document.querySelector('.message-list');

      if (container) {
        const targetScroll = container.scrollHeight - container.clientHeight;
        const startScroll = container.scrollTop;
        const distance = targetScroll - startScroll;

        // 这里设置为 800 毫秒 (0.8秒)。数字越大越慢
        const duration = 800;
        let startTime = null;

        const animation = (currentTime) => {
          if (startTime === null) startTime = currentTime;
          const timeElapsed = currentTime - startTime;
          const progress = Math.min(timeElapsed / duration, 1);

          // 缓动曲线算法 (Ease-Out)：起步略快，快到终点时极其缓慢、柔和地停下
          const easeProgress = 1 - Math.pow(1 - progress, 4);

          container.scrollTop = startScroll + distance * easeProgress;

          // 如果还没到达设定时间，继续下一帧动画
          if (timeElapsed < duration) {
            requestAnimationFrame(animation);
          }
        };

        requestAnimationFrame(animation);
      } else {
        // 兜底方案
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
      }
    }, 100);
  };

  useEffect(() => {
    // 在明确没有执行跳转任务时，才允许滚到底部
    if (!targetMsgId) {
      scrollToBottom();
    }
  }, [messages.length]);

  useEffect(() => {
    if (targetMsgId) {
      setTimeout(() => {
        const el = document.getElementById(`msg-${targetMsgId}`);
        if (el) {
          // block: 'center' 会让图表居中在屏幕上
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          el.style.transition = 'background-color 0.8s ease';
          el.style.backgroundColor = '#e6f4ff';
          setTimeout(() => { el.style.backgroundColor = ''; }, 1000);
        }
        // 高亮完成后，把 ID 清空，不触发任何其他滚动
        setTargetMsgId(null);
      }, 200);
    }
  }, [targetMsgId]); // 依赖项仅为 targetMsgId

  // 监听 activeSessionId，只要切换了左侧的对话，就把 RAG 预估补偿值清零
  useEffect(() => {
    setRagOffset(0);
  }, [activeSessionId]);

  const handleSend = async (text = null, historyOverride = null, isForced = false) => {
    const query = text || inputValue;
    if (!query.trim()) return;

    const currentHistory = historyOverride !== null ? historyOverride : messages;
    const newMessages = [...currentHistory, { id: Date.now(), role: 'user', content: query }];
    
    setMessages(newMessages);
    setInputValue('');

    const reqSessionId = activeSessionId;
    setLoadingMap(prev => ({ ...prev, [reqSessionId]: true })); // 开启当前会话的 loading

    // ==========================================
    // 动态进度：后端通过 SSE 推送实时进度
    // ==========================================
    setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "正在连接 AI 引擎…" }));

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

      // 读取 SSE 流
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
            } else if (event.type === 'done') {
              doneReceived = true;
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
                mode
              } = data;

              // 自动校准 Token 估算系数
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
                sub_results: sub_results || [],
                mode: mode || 'simple'
              }]);
            } else if (event.type === 'error') {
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
        setMessages([...newMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: `已手动停止生成。`
        }]);
      } else {
        setMessages([...newMessages, {
          id: Date.now() + 1,
          role: 'system',
          message: `请求失败: ${error.message}`
        }]);
      }
    } finally {
      setLoadingMap(prev => ({ ...prev, [reqSessionId]: false }));
      setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: '' }));
      abortControllerRef.current = null;
    }
  };

  const handleStop = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
  };

  const handleEditSubmit = (msgId) => {
    if (!editContent.trim()) return;
    const msgIndex = messages.findIndex(m => m.id === msgId);
    if (msgIndex === -1) return;
    
    const newHistory = messages.slice(0, msgIndex);
    setEditingMsgId(null);
    handleSend(editContent, newHistory);
  };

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

  const handleRegenerate = (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex <= 0) return; 
    const userMsg = messages[msgIndex - 1];
    if (userMsg.role !== 'user') return;
    const newHistory = messages.slice(0, msgIndex - 1);
    handleSend(userMsg.content, newHistory, true);
  };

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

  const handleAnalyzeData = async (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex === -1) return;
    const systemMsg = messages[msgIndex];
    const userMsg = messages[msgIndex - 1];

    // 复杂多维度模式：将子结果数据合并传给分析接口
    if (systemMsg.mode === 'complex' && systemMsg.sub_results?.length > 0) {
      const analysisQuery = "请结合业务背景，对上方的多维度数据结果进行深度总结与分析。";
      const userMsgId = Date.now();
      const newMessages = [...messages, { id: userMsgId, role: 'user', content: analysisQuery }];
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
    const userMsgId = Date.now(); // 固定下 ID
    const newMessages = [...messages, { id: userMsgId, role: 'user', content: analysisQuery }];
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
        tokens: response.data.token_usage?.ai // <--- 新增分析结果的 AI Token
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

  const handleExtractRule = async (systemMsgId) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex === -1) return;

    // 截取到当前消息为止的历史上下文，发给后端分析
    const historyToAnalyze = messages.slice(0, msgIndex + 1);

    const hide = message.loading('AI 正在深度阅读上下文，提炼业务规则...', 0);
    try {
      const res = await axios.post(`${API_BASE}/api/extract_rule`, {
        history: historyToAnalyze,
        llm_id: myLlmId,
        username: currentUser?.username || 'default_user', 
        scope: 'personal',
        tenant_id: currentUser?.tenant_id || 'default_tenant'
      });
      hide();

      const extractedRules = res.data.rules || [];
      
      if (extractedRules.length === 0) {
        message.info("上下文中没有检测到明确的业务规则定义。");
      } else {
        // 构建优雅的多行弹窗提示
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

  const handleDataUpdate = (msgId, newSql, newData, newChartType) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, sql: newSql, data: newData, chart_suggestion: newChartType } : msg
    );
    setMessages(updatedMessages);
  };

  const handleSubDataUpdate = (msgId, updatedSubResults) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, sub_results: updatedSubResults } : msg
    );
    setMessages(updatedMessages);
  };

  const handleThoughtProcessUpdate = (msgId, text) => {
    const updatedMessages = messages.map(msg =>
      msg.id === msgId ? { ...msg, thought_process: text } : msg
    );
    setMessages(updatedMessages);
  };

  const handleChartTypeChange = (msgId, newChartType) => {
    const updatedMessages = messages.map(msg => 
      msg.id === msgId ? { ...msg, chart_suggestion: newChartType } : msg
    );
    setMessages(updatedMessages);
  };

  const handleAnswerFeedback = async (systemMsgId, feedbackType) => {
    const msgIndex = messages.findIndex(m => m.id === systemMsgId);
    if (msgIndex <= 0) return;

    const systemMsg = messages[msgIndex];
    const userMsg = messages[msgIndex - 1];
    if (!systemMsg || !userMsg || userMsg.role !== 'user') return;

    const updatedMessages = messages.map(msg => 
      msg.id === systemMsgId ? { ...msg, feedback: feedbackType } : msg
    );
    setMessages(updatedMessages);

    try {
      await axios.post(`${API_BASE}/api/answer_feedback`, {
        username: currentUser?.username || 'default_user',
        query: userMsg.content || userMsg.message || '',
        answer: systemMsg.message || systemMsg.content || '',
        sql: systemMsg.sql || null,
        feedback_type: feedbackType
      });
      if (feedbackType === 'like') {
        message.success('已点赞！系统将固化该正确逻辑。');
      } else {
        message.warning('已反馈！错误的记忆已被系统即时抹除。');
      }
    } catch (error) {
      message.error(error.response?.data?.detail || '反馈提交失败，请稍后重试');
    }
  };

  const handleOpenPushModal = (msg) => {
    setMsgToPush(msg);
    setSelectedDashboards([]);
    setNewDbName('');
    setIsPushModalVisible(true);
  };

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

    // 直接用 App 传进来的真实 ID
    let currentSessionId = activeSessionId; 
    let chartTitle = msgToPush.title;
    let originalQuestion = "分析看盘图表";

    const msgIndex = messages.findIndex(m => m.id === msgToPush.id);
    if (msgIndex !== -1) {
      for (let i = msgIndex - 1; i >= 0; i--) {
        if (messages[i].role === 'user') {
          originalQuestion = messages[i].content; // 1. 强制记录原话

          if (!chartTitle) {
            chartTitle = messages[i].content; // 2. 如果碰巧大模型没给标题，就用原话兜底做标题
          }
          break; // 找到最近的一句提问就停止寻找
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

  const handleForceRefreshSuggestions = async () => {
    setIsRefreshingSugg(true);
    try {
      const res = await axios.post(`${API_BASE}/api/refresh_suggestions`, { llm_id: myLlmId });
      setDynamicSuggestions(res.data.data); // 更新前端的推荐问题列表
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
          /* ==========================================
           * 美化升级：居中的空状态 (Empty State) 欢迎页
           * ========================================== */
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', minHeight: '85%', padding: '40px 20px' }}>

            {/* 1. 品牌 Logo 与欢迎语 */}
            <img
              src="/logo.png"
              alt="Logo"
              style={{ width: '80px', height: '80px', marginBottom: '20px', objectFit: 'contain', filter: 'drop-shadow(0 4px 12px rgba(0,0,0,0.08))' }}
              onError={(e) => e.target.style.display = 'none'} // 防止图片丢失时显示破图图标
            />
            <h2 style={{ fontSize: '24px', fontWeight: 600, color: '#1f2937', marginBottom: '48px', letterSpacing: '1px' }}>
              今天想探索什么业务数据？
            </h2>

            {/* 2. 居中的推荐问题区域 (限制最大宽度，保证排版优雅) */}
            <div style={{ width: '100%', maxWidth: '800px' }}>

                {/* 头部标题与操作区 */}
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

                {/* 内容渲染区 */}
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
            return (
              <div key={item.id || index} id={`msg-${item.id}`} className={`message-wrapper ${item.role}`} style={{ display: 'flex', marginBottom: '24px', flexDirection: item.role === 'user' ? 'row-reverse' : 'row' }}>
                <div className="avatar" style={{ width: '40px', height: '40px', borderRadius: '50%', backgroundColor: item.role === 'user' ? '#1677ff' : '#52c41a', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '20px', flexShrink: 0, margin: item.role === 'user' ? '0 0 0 16px' : '0 16px 0 0' }}>
                  {item.role === 'user' ? <UserOutlined /> : <RobotOutlined />}
                </div>
                
                <div className="message-content" style={{ maxWidth: '80%', display: 'flex', flexDirection: 'column', alignItems: item.role === 'user' ? 'flex-end' : 'flex-start' }}>
                  
                  <div style={{ 
                    position: 'relative', // <--- 关键新增：为底部角标提供相对定位
                    backgroundColor: item.role === 'user' ? '#1677ff' : '#f5f7fa', 
                    color: item.role === 'user' ? '#fff' : '#333', 
                    padding: item.tokens !== undefined ? '12px 16px 24px 16px' : '12px 16px', // <--- 关键新增：如果有 token，底部 padding 加大到 24px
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
                        {item.thought_process && <DeepThink thoughtText={item.thought_process} />}
                        <ReactMarkdown>
                          {item.message || item.content}
                        </ReactMarkdown>
                      </div>
                    )}

                    {/* 🌟 核心新增：Token 角标 UI */}
                    {item.tokens !== undefined && (
                      <div style={{
                        position: 'absolute',
                        bottom: '4px',
                        right: '8px',
                        fontSize: '11px',
                        color: item.role === 'user' ? 'rgba(255,255,255,0.65)' : '#a3a3a3',
                        userSelect: 'none',   // 防止框选复制时带入文字
                        pointerEvents: 'none',
                        fontFamily: 'Consolas, Monaco, monospace'
                      }}>
                        {item.tokens} tokens
                      </div>
                    )}
                  </div>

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

                  {item.sql && (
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

                  {/* 复杂问题多子结果渲染 — 同时适配 mode 判断和 sub_results 兜底 */}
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
                                  {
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
                                  {
                                    key: 'rules',
                                    label: <span style={{ fontWeight: 500 }}>📋 匹配规则</span>,
                                    children: (
                                      <div style={{ padding: '16px 0' }}>
                                        <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap' }}>
                                          {Array.isArray(sub.matched_rules) && sub.matched_rules.length > 0
                                            ? sub.matched_rules.join('\n\n')
                                            : '该子任务未命中业务规则'}
                                        </div>
                                      </div>
                                    ),
                                  },
                                  {
                                    key: 'prompt',
                                    label: <span style={{ fontWeight: 500 }}>📝 Prompt</span>,
                                    children: (
                                      <div style={{ padding: '16px 0' }}>
                                        <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 8, fontSize: 12, lineHeight: 1.5, overflowX: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all', margin: 0, border: '1px solid #e8e8e8', maxHeight: '300px', overflowY: 'auto' }}>
                                          {sub.sql_generation_prompt || '（无 Prompt）'}
                                        </pre>
                                      </div>
                                    ),
                                  },
                                ]}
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
                            <details style={{ marginTop: 12 }}>
                              <summary style={{ cursor: 'pointer', fontSize: 13, color: '#666', fontWeight: 500 }}>
                                📋 匹配规则 & Prompt
                              </summary>
                              <div style={{ marginTop: 8, border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                                <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                                <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '120px', overflowY: 'auto' }}>
                                  {Array.isArray(sub.matched_rules) && sub.matched_rules.length > 0
                                    ? sub.matched_rules.join('\n\n')
                                    : '该子任务未命中业务规则'}
                                </div>
                              </div>
                              <div style={{ marginTop: 8, border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                                <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给模型的 Prompt</div>
                                <pre style={{ fontSize: '12px', color: '#333', lineHeight: '1.5', whiteSpace: 'pre-wrap', wordBreak: 'break-all', margin: 0, maxHeight: '200px', overflowY: 'auto' }}>
                                  {sub.sql_generation_prompt || '（无 Prompt）'}
                                </pre>
                              </div>
                            </details>
                            </div>
                          ),
                        }))}
                        style={{ background: '#fff', borderRadius: 8 }}
                      />
                    </div>
                  )}

                  {item.role === 'system' && (
                    <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '12px', marginTop: '12px' }}>
                      {item.mode === 'complex' ? (
                        <>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                            <div style={{ fontSize: '12px', color: '#888', lineHeight: '1.6' }}>
                              📊 各子任务独立召回业务规则与术语，请在下方各维度标签页中查看
                            </div>
                          </div>
                          <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给 SQL 生成模型的 Prompt</div>
                            <div style={{ fontSize: '12px', color: '#888', lineHeight: '1.6' }}>
                              📊 各子任务独立拼接 Prompt，请在下方各维度标签页中查看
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

                      {/* 将 justifyContent 改为 space-between，让左边放按钮，右边放模型标签 */}
                      <div style={{ display: 'flex', gap: '16px', justifyContent: 'space-between', alignItems: 'center', borderTop: '1px dashed #e5e7eb', paddingTop: '10px' }}>
                        
                        {/* 左侧：原有的操作按钮组 */}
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

                          <Tooltip title="点踩这条回答，帮助 AI 避免类似问题">
                            <Button
                              type="text"
                              size="small"
                              icon={item.feedback === 'dislike' ? <DislikeFilled /> : <DislikeOutlined />}
                              onClick={() => handleAnswerFeedback(item.id, 'dislike')}
                              style={{ color: item.feedback === 'dislike' ? '#ff4d4f' : '#888', fontSize: '13px' }}
                            >
                              点踩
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

                        {/* 右侧新增的 AI 防伪标签 */}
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
             <div style={{ padding: '12px 16px', borderRadius: '12px', backgroundColor: '#f5f7fa', display: 'flex', alignItems: 'center' }}>
               <Spin size="small" style={{ marginRight: 8 }} />
               <span style={{ color: '#666' }}>{loadingTextMap[activeSessionId] || "AI 正在思考中..."}</span>
             </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="input-area" style={{ backgroundColor: '#fff', padding: '16px 20px', borderRadius: '16px', boxShadow: '0 -4px 20px rgba(0,0,0,0.06)', margin: '0 20px 20px 20px', border: '1px solid #e5e7eb' }}>
        
        {/* 整体改为垂直堆叠布局 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}> 
          
          {/* 置顶的无边框输入框，随内容自然向上撑开 */}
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
            autoSize={{ minRows: 1, maxRows: 5 }} // 最小1行，最大5行
            style={{ 
              borderRadius: 0, 
              padding: 0, 
              fontSize: '15px', 
              border: 'none',       // 去掉原本的边框
              boxShadow: 'none',    // 去掉发光阴影
              resize: 'none',       // 禁止手动拉伸
              backgroundColor: 'transparent'
            }}
            disabled={currentLoading}
          />
          
          {/* 底部工具栏 */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            
            {/* 左侧：仪表盘和未来可能拓展的工具（如清空记忆、上传文件等） */}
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
                {/* 胶囊样式仪表盘 */}
                <div style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '8px', padding: '4px 10px', background: '#f5f7fa', borderRadius: '20px', border: '1px solid #f0f0f0' }}>
                  <Progress 
                    type="dashboard" 
                    percent={contextPercent} 
                    size={20} // 缩小仪表盘本身
                    strokeColor={progressColor}
                    strokeWidth={16}
                    format={() => ''} // 隐藏中间的数字
                    style={{ margin: 0 }} 
                  />
                  <span style={{ fontSize: '13px', color: '#666', fontWeight: 500, fontFamily: 'monospace' }}>
                    {contextPercent}%
                  </span>
                </div>
              </Tooltip>

              {/* 未来可以在这里继续添加：<Button type="text" icon={<PaperClipOutlined />} /> */}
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
                  // 如果输入框全是空格或为空，发送按钮变灰不可点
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
        title="📌 将图表推送到数据看板"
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