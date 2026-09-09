/**
 * 主工作区组件——AI 数据探索的核心交互界面。
 *
 * 负责管理用户与 AI 的完整对话流程：
 * - SSE 流式对话：通过 fetch + ReadableStream 消费后端 /api/ask 的 Server-Sent Events
 * - 动态进度显示：实时展示"正在连接 AI 引擎/读取表结构/生成 SQL/执行查询"等阶段
 * - 深度思考面板：折叠式展示 AI 的思考过程（业务意图→取数步骤→技术映射）
 * - 本轮 Token 仪表盘：展示最近一次问答的模型总消耗
 * - 回答后操作工具栏：重新生成、点赞/点踩、存入知识库、提炼业务规则
 * - 图表推送到看板：将当前回答的图表/数据推送到指定看板
 * - 推荐问题系统：AI 根据数据源结构自动生成探索建议
 *
 * SSE 流式协议说明：
 * data: {"type": "progress", "msg": "..."}    -- 阶段进度更新
 * data: {"type": "done", "data": {...}}       -- 最终结果
 * data: {"type": "error", "msg": "..."}       -- 错误信息
 */
import React, { useState, useEffect, useMemo, useRef } from 'react';
import { Input, Button, Spin, Modal, Checkbox,
  Divider, message, Tag, Space, Tooltip, Progress, Tabs, Select } from 'antd';
import {
  UserOutlined, RobotOutlined, SendOutlined, EditOutlined, SyncOutlined, BookOutlined,
  ReloadOutlined, SaveOutlined, BulbOutlined, StopOutlined, VerifiedOutlined,
  LikeOutlined, DislikeOutlined, LikeFilled, DislikeFilled, CopyOutlined,
  CheckCircleOutlined, RightOutlined, ClockCircleOutlined, CloseCircleOutlined,
  DatabaseOutlined, ExpandOutlined } from '@ant-design/icons';
import axios from 'axios';
import ArtifactFilterButton from './analysis/ArtifactFilterButton';
import SaveAnalysisTemplateButton from './analysis/SaveAnalysisTemplateButton';
import TemplateLibraryButton from './analysis/TemplateLibraryButton';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import API_BASE from '../config';
import { readSseEvents, reduceAnalysisResource, toUiStreamEvent } from '../streaming';

/**
 * Markdown 渲染器——内置 GFM 插件，支持表格 / 删除线 / 任务列表等扩展语法。
 */
const Markdown = ({ children }) => (
  <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
);

const LazyResultPanel = React.lazy(() => import('./ResultPanel'));
const ResultPanel = props => (
  <React.Suspense fallback={(
    <div style={{ padding: 16, color: '#64748b', background: '#f8fafc', borderRadius: 8 }}>
      正在加载数据结果组件…
    </div>
  )}>
    <LazyResultPanel {...props} />
  </React.Suspense>
);

export class WorkspaceErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error('问数工作区渲染失败，已启用恢复界面', error, info);
  }

  componentDidUpdate(previousProps) {
    if (this.state.error && previousProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    return <div style={{ margin: 'auto', maxWidth: 560, padding: 24, background: '#fff', border: '1px solid #ffe58f', borderRadius: 10 }}>
      <div style={{ fontSize: 16, fontWeight: 600, color: '#ad6800' }}>当前会话显示异常</div>
      <div style={{ marginTop: 8, color: '#667085', lineHeight: 1.6 }}>
        任务和已完成结果仍保存在服务端。可先切换到其他会话，或重新加载页面恢复最新快照。
      </div>
      <Space style={{ marginTop: 14 }}>
        <Button type="primary" onClick={() => window.location.reload()}>重新加载并恢复</Button>
        <Button onClick={() => this.setState({ error: null })}>再试一次</Button>
      </Space>
    </div>;
  }
}

/**
 * 深度思考折叠面板组件。
 *
 * 用于展示 AI 生成 SQL 前的思考链（thought_process），
 * 点击标题栏可展开/收起，首次收到思考内容时自动展开。
 *
 * @param {string} thoughtText - AI 思考过程的 Markdown 文本
 */
const DeepThink = ({ thoughtText, defaultExpanded = false }) => {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const prevContent = useRef(thoughtText);

  // 首次收到思考内容时自动展开
  useEffect(() => {
    if (thoughtText && !prevContent.current) {
      const timer = window.setTimeout(() => setExpanded(true), 0);
      prevContent.current = thoughtText;
      return () => window.clearTimeout(timer);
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
        <span style={{ fontWeight: 500 }}>分析依据</span>
        {!hasContent && <span style={{ fontSize: '12px', color: '#bbb', marginLeft: '6px', fontWeight: 400 }}>可在需要时生成数据解读报告</span>}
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
              暂无补充解读。结果卡中的数据凭证、来源和验证信息可用于核对本次结论。
            </span>
          )}
        </div>
      </div>
    </div>
  );
};

/**
 * 编号步骤标题（①②③）——pill 徽章式，用于关联来源 / 查询结果 / 结论等分块标题。
 */
const StepHeading = ({ number, label, color = '#1d2939', gradient = 'linear-gradient(135deg, #1677ff 0%, #0958d9 100%)', style }) => (
  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, ...style }}>
    <span style={{
      display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
      minWidth: 24, height: 24, padding: '0 6px', borderRadius: 7,
      background: gradient, color: '#fff', fontSize: 13, fontWeight: 600, lineHeight: 1
    }}>{number}</span>
    <span style={{ fontSize: 14, fontWeight: 650, color }}>{label}</span>
  </div>
);

const QUERY_TASK_TEMPLATE = [
  { id: 'understanding', title: '确认问题口径' },
  { id: 'validating', title: '核对数据来源与取数范围' },
  { id: 'producing', title: '生成数据结果与结论' }
];

const STAGE_TASK_MAP = {
  data_source_restore_started: 'understanding',
  data_source_restored: 'understanding',
  data_source_restore_failed: 'understanding',
  data_source_missing: 'understanding',
  query_context_ready: 'understanding',
  context_gate: 'understanding',
  intent_rewritten: 'understanding',
  rules_retrieved: 'validating',
  ddl_retrieved: 'validating',
  rag_quality_gate_blocked: 'validating',
  planning: 'understanding',
  planned: 'understanding',
  decomposing: 'understanding',
  decomposed: 'understanding',
  checking_cache: 'validating',
  exact_sql_cache_checked: 'validating',
  similar_sql_retrieved: 'validating',
  selecting_sources: 'validating',
  executing: 'producing',
  subtask_done: 'producing',
  generating_sql: 'producing',
  sql_pipeline_finished: 'producing',
  sql_draft: 'producing',
  sql_validation: 'producing',
  result_analysis: 'producing',
  adaptive_followup: 'producing',
  summarizing: 'producing',
  formatting: 'producing',
  complex_done: 'producing'
};

const createInitialQueryTasks = () => QUERY_TASK_TEMPLATE.map((task, index) => ({
  ...task,
  index,
  status: index === 0 ? 'running' : 'pending',
  details: index === 0 ? ['正在理解您的问题与已确认的上下文…'] : []
}));

const resolveTaskId = (stage) => STAGE_TASK_MAP[stage] || stage;

// Stream events contain both user-facing progress and implementation details.
// Keep the live card useful without exposing cache/RAG/LLM plumbing as if it
// were part of the business conclusion.
const getUserFacingTaskDetail = (event, taskId) => {
  const msg = event.msg || event.message || '';
  const detail = event.detail || {};
  if (!msg) return '';
  if (event.status === 'error' || /(失败|中断|未召回|缺少|超时|存在多个|需要确认)/.test(msg)) return msg;

  if (event.stage === 'context_gate') {
    return detail.action && detail.action !== 'independent' ? msg : '';
  }
  if (event.stage === 'intent_rewritten') {
    return detail.changed ? msg : '';
  }
  if (event.stage === 'similar_sql_retrieved' || event.stage === 'checking_cache') return '';
  if (event.stage === 'formatting' && Number.isFinite(Number(detail.row_count))) {
    return `已整理 ${Number(detail.row_count)} 行 × ${Number(detail.column_count || 0)} 列`;
  }

  // While work is in progress, one concrete current action is valuable. Once
  // a phase is complete, only material business facts and warnings remain.
  return event.status === 'running' || taskId === 'producing' ? msg : '';
};

const mergeQueryTaskEvent = (tasks, event) => {
  const taskId = resolveTaskId(event.stage);
  const targetIndex = tasks.findIndex(task => task.id === taskId);
  if (targetIndex < 0) return tasks;

  const rawStatus = event.status || 'running';
  // Backend stages are finer-grained than the three UI phases. A completed
  // substage must not prematurely complete its containing UI phase.
  const status = STAGE_TASK_MAP[event.stage] && rawStatus === 'done' ? 'running' : rawStatus;
  const msg = getUserFacingTaskDetail(event, taskId);
  const eventSeq = Number(event.seq || 0);
  const furthestStartedIndex = tasks.reduce((furthest, task, index) =>
    task.status !== 'pending' ? Math.max(furthest, index) : furthest, -1);

  return tasks.map((task, index) => {
    if (index < targetIndex && task.status !== 'error') {
      return { ...task, status: 'done' };
    }
    if (index === targetIndex) {
      const details = msg && !task.details.includes(msg)
        ? [...task.details.slice(-3), msg]
        : task.details;
      if (eventSeq && Number(task.last_event_seq || 0) >= eventSeq) return task;
      const terminal = ['done', 'error', 'skipped', 'cancelled'].includes(task.status);
      const isLateRunningEvent = status === 'running' && (terminal || targetIndex < furthestStartedIndex);
      return {
        ...task,
        status: isLateRunningEvent ? task.status : status,
        details,
        last_event_seq: eventSeq || task.last_event_seq
      };
    }
    return task;
  });
};

const finishRunningQueryTasks = (tasks, hasError = false) => tasks.map(task => {
  if (task.status === 'running') {
    return { ...task, status: hasError ? 'error' : 'done' };
  }
  if (task.status === 'pending') return { ...task, status: 'skipped' };
  return task;
});

const isPersistentlyValuableTaskDetail = detail => /(失败|中断|未召回|缺少|超时|需要确认|已重写|继承|\d+\s*行\s*×\s*\d+\s*列)/.test(String(detail || ''));

const QueryTaskList = ({ tasks = [], compact = false, onRetry, onSkip }) => {
  if (!tasks.length) return null;

  const statusIcon = (status) => {
    if (status === 'done') return <CheckCircleOutlined style={{ color: '#52c41a' }} />;
    if (status === 'error' || status === 'stale') return <CloseCircleOutlined style={{ color: status === 'stale' ? '#faad14' : '#ff4d4f' }} />;
    if (status === 'skipped') return <ClockCircleOutlined style={{ color: '#8c8c8c' }} />;
    if (status === 'cancelled') return <StopOutlined style={{ color: '#8c8c8c' }} />;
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
      {tasks.map((task) => {
        const latestDetail = task.details?.[task.details.length - 1];
        const persistentDetail = [...(task.details || [])].reverse().find(isPersistentlyValuableTaskDetail);
        const visibleDetail = task.status === 'running' ? latestDetail : persistentDetail;
        return <div key={task.id} style={{ display: 'grid', gridTemplateColumns: '22px 1fr', columnGap: 8, padding: '6px 0' }}>
          <div style={{ paddingTop: 2 }}>{statusIcon(task.status)}</div>
          <div>
            <div style={{ fontSize: 13, fontWeight: 500, color: task.status === 'pending' ? '#999' : '#333' }}>
              {task.title}
            </div>
            {visibleDetail && task.status !== 'pending' && (
              <div style={{ marginTop: 3, fontSize: 12, color: '#666', lineHeight: 1.5 }}>
                {visibleDetail}
              </div>
            )}
            {(task.status === 'error' || task.status === 'stale') && <Space size={10}>
              {onRetry && <Button size="small" type="link" style={{ padding: 0, marginTop: 3 }} onClick={() => onRetry(task)}>在独立分支重试此步骤</Button>}
              {onSkip && <Button size="small" type="link" style={{ padding: 0, marginTop: 3, color: '#8c8c8c' }} onClick={() => onSkip(task)}>跳过此步骤</Button>}
            </Space>}
          </div>
        </div>;
      })}
    </div>
  );
};

const VerificationCard = ({ verification, expanded = false }) => {
  const valuableChecks = (verification?.checks || []).filter(check =>
    check.status === 'warning' || check.status === 'error' || check.id === 'truncation'
  );
  if (!valuableChecks.length) return null;
  const content = (
    <div style={{ marginTop: 8, display: 'grid', gap: 6 }}>
        {valuableChecks.map(check => (
          <div key={check.id} style={{ fontSize: 12, color: check.status === 'warning' ? '#ad6800' : '#3f6600', background: check.status === 'warning' ? '#fffbe6' : '#f6ffed', padding: '6px 8px', borderRadius: 6 }}>
            {check.status === 'warning' ? '⚠' : '✓'} {check.label}：{check.detail}
          </div>
        ))}
    </div>
  );
  if (expanded) return <div style={{ marginTop: 10 }}><div style={{ fontSize: 13, color: '#4b5563', fontWeight: 600 }}>结果完整性</div>{content}</div>;
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 13, color: '#4b5563', fontWeight: 500 }}>查看结果完整性</summary>
      {content}
    </details>
  );
};

const GENERIC_LOGIC_DETAILS = new Set([
  '已应用查询条件和权限范围',
  '按请求的业务维度进行分组',
  '已按查询要求排序',
  '结果按安全上限展示',
  '已按已校验的业务查询逻辑处理'
]);

const getValuableLogicSteps = logicPlan => (logicPlan?.steps || []).filter(step => {
  const detail = String(step.detail || '').trim();
  if (!detail || step.id === 'scope' || GENERIC_LOGIC_DETAILS.has(detail)) return false;
  if (step.id === 'aggregate' && /^(?:计数|求和|平均值|最小值|最大值)(?:、(?:计数|求和|平均值|最小值|最大值))*等汇总计算$/.test(detail)) return false;
  return true;
});

const LogicPlanCard = ({ logicPlan, expanded = false }) => {
  const valuableSteps = getValuableLogicSteps(logicPlan);
  if (!valuableSteps.length) return null;
  const content = (
    <div style={{ marginTop: 8, borderLeft: '2px solid #91caff', paddingLeft: 10 }}>
        {valuableSteps.map((step, index) => (
          <div key={`${step.id}-${index}`} style={{ fontSize: 12, lineHeight: 1.65, color: '#4b5563', marginBottom: 4 }}>
            <b>{index + 1}. {step.label || step.title || '处理步骤'}</b>：{step.detail}
          </div>
        ))}
    </div>
  );
  if (expanded) return <div style={{ marginTop: 10 }}><div style={{ fontSize: 13, color: '#4b5563', fontWeight: 600 }}>取数口径</div>{content}</div>;
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 13, color: '#4b5563', fontWeight: 500 }}>查看取数口径</summary>
      {content}
    </details>
  );
};

const DataPreview = ({ rows = [], emptyText = '本步骤未返回数据。', maxRows = 20, maxColumns = 30 }) => {
  if (!rows.length) return <div style={{ fontSize: 12, color: '#999', marginTop: 8 }}>{emptyText}</div>;
  const columns = Object.keys(rows[0]).slice(0, maxColumns);
  const cellStyle = {
    textAlign: 'left',
    padding: '6px 8px',
    maxWidth: 200,
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    fontSize: 12
  };
  return (
    <div style={{ overflowX: 'auto', marginTop: 8 }}>
      <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 12 }}>
        <thead><tr>{columns.map(col => <th key={col} title={col} style={{ ...cellStyle, background: '#fafafa', borderBottom: '1px solid #eee', color: '#4b5563', fontWeight: 600 }}>{col}</th>)}</tr></thead>
        <tbody>{rows.slice(0, maxRows).map((row, index) => <tr key={index}>{columns.map(col => <td key={col} title={String(row[col] ?? '-')} style={{ ...cellStyle, borderBottom: '1px solid #f3f4f6' }}>{String(row[col] ?? '-')}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
};

// 保留业务表注释名，只移除历史 DDL 格式可能携带的标记前缀。
const formatSourceDisplayName = (source, index = 0) => {
  const cleaned = String(source?.display_name || '')
    .replace(/^\s*(?:\/\*\s*)?table\s+comment\s*:\s*/i, '')
    .replace(/\s*\*\/\s*$/, '')
    .trim();
  return cleaned || `相关业务数据 ${index + 1}`;
};

const SourceValidationSummary = ({ sources = [], onOpen, onOpenSource }) => {
  const visibleSources = sources.filter(source => source.status !== 'not_used');
  if (!visibleSources.length) return null;
  const readyCount = visibleSources.filter(source => source.preview_status === 'ready').length;
  const confirmedCount = visibleSources.filter(source => source.status === 'confirmed').length;
  const sourcesConfirmed = confirmedCount === visibleSources.length;
  return <div style={{ width: '100%', marginTop: 12, padding: '11px 13px', border: '1px solid #d6e4ff', background: '#f7fbff', borderRadius: 10 }}>
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
      <div>
        <div style={{ fontSize: 13, fontWeight: 650, color: '#175cd3' }}><DatabaseOutlined style={{ marginRight: 7 }} />{sourcesConfirmed ? '实际取数来源' : '正在核对关联数据'}</div>
        <div style={{ marginTop: 3, fontSize: 12, color: '#667085' }}>
          {sourcesConfirmed ? `SQL 已确认使用 ${confirmedCount} 个数据来源。` : `先展示可能相关的数据；SQL 确认后只保留实际使用的来源。`} {readyCount}/{visibleSources.length} 个脱敏样本已就绪。
        </div>
      </div>
      {onOpen && <Button size="small" type="primary" ghost icon={<ExpandOutlined />} onClick={() => onOpen()}>打开数据验证</Button>}
    </div>
    <div style={{ display: 'grid', gap: 8, marginTop: 10 }}>
      {visibleSources.map((source, index) => {
        const sample = source.preview_artifact?.preview || [];
        const sourceId = source.id || source.source_key || String(index);
        return <section key={sourceId} style={{ padding: '10px 11px', background: '#fff', border: '1px solid #e6f4ff', borderRadius: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
            <div style={{ minWidth: 0 }}>
              <b style={{ fontSize: 13 }}>{formatSourceDisplayName(source, index)}</b>
              <div style={{ marginTop: 4 }}>
                <Tag color={source.status === 'confirmed' ? 'green' : 'blue'}>{source.status === 'confirmed' ? 'SQL 已确认' : '待 SQL 确认'}</Tag>
                <Tag color={source.preview_status === 'ready' ? 'green' : source.preview_status === 'failed' || source.preview_status === 'restricted' ? 'default' : 'processing'}>{source.preview_status === 'ready' ? '脱敏样本已就绪' : source.preview_status === 'failed' ? '样本暂不可用' : source.preview_status === 'restricted' ? '当前角色无样本权限' : '正在准备脱敏样本'}</Tag>
              </div>
            </div>
            {sample.length > 3 && onOpenSource && <Button size="small" onClick={() => onOpenSource(sourceId)}>查看更多样本</Button>}
          </div>
          <div style={{ marginTop: 5, fontSize: 12, color: '#667085' }}>{source.reason || (source.status === 'confirmed' ? '本次 SQL 已实际使用该来源。' : '与当前问题相关，正在确认是否用于最终取数。')}</div>
          {sample.length > 0
            ? <DataPreview rows={sample} maxRows={3} maxColumns={6} emptyText="当前租户范围内没有可展示的样本。" />
            : source.preview_status === 'ready'
              ? <div style={{ marginTop: 7, fontSize: 12, color: '#8c8c8c' }}>样本查询已完成，当前权限范围内无数据行。</div>
              : source.preview_status === 'pending' && <div style={{ marginTop: 7, fontSize: 12, color: '#8c8c8c' }}>样本准备中…</div>}
        </section>;
      })}
    </div>
  </div>;
};

const DataValidationWorkspace = ({ open, onClose, sources = [], activityFeed = [], sqlDraft = null, runId, active = false, onInterrupt, interrupting = false, focusSourceId = null }) => {
  const [activeTab, setActiveTab] = useState('sources');
  const [filters, setFilters] = useState({});
  const [previewOverrides, setPreviewOverrides] = useState({});
  const effectiveSelectedSourceId = focusSourceId ?? null;
  const readyCount = sources.filter(source => source.preview_status === 'ready').length;
  const confirmedCount = sources.filter(source => source.status === 'confirmed').length;
  const visibleSources = effectiveSelectedSourceId === null ? sources : sources.filter((source, index) => (source.id || source.source_key || String(index)) === effectiveSelectedSourceId);
  return <Modal open={open} onCancel={onClose} footer={null} width="min(1180px, calc(100vw - 32px))" style={{ top: 16 }} styles={{ body: { maxHeight: 'calc(100vh - 130px)', overflowY: 'auto', padding: '8px 2px 4px' } }} title={<span><DatabaseOutlined style={{ color: '#1677ff', marginRight: 8 }} />数据验证工作区</span>}>
    <div style={{ padding: '0 14px 14px' }}>
      <div style={{ color: '#667085', fontSize: 13, lineHeight: 1.65 }}>在这里核对关联数据、SQL 实际取数来源与脱敏样本。所有搜索只作用于已加载的样本，不会改变最终查询结果。</div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, margin: '12px 0' }}>
        <Tag color="blue">当前来源 {sources.length}</Tag>
        <Tag color={confirmedCount ? 'green' : 'gold'}>SQL 已确认 {confirmedCount}</Tag>
        <Tag color={readyCount === sources.length ? 'green' : 'processing'}>样本就绪 {readyCount}/{sources.length}</Tag>
        {runId && <Tag>任务可恢复</Tag>}
        {onInterrupt && <Button size="small" danger icon={<StopOutlined />} loading={interrupting} onClick={onInterrupt}>中断后续分析</Button>}
      </div>
      <Tabs activeKey={activeTab} onChange={setActiveTab} items={[
        {
          key: 'sources', label: `来源与样本 (${sources.length})`, children: <div style={{ display: 'grid', gap: 10 }}>
            {visibleSources.map((source) => {
              const index = sources.indexOf(source);
              const query = filters[source.id || index] || '';
              const sample = previewOverrides[source.preview_artifact?.id] || source.preview_artifact?.preview || [];
              const rows = sample.filter(row => !query || Object.values(row).some(value => String(value ?? '').toLowerCase().includes(query.toLowerCase())));
              return <section key={source.id || source.source_key || index} style={{ border: '1px solid #e4e7ec', borderRadius: 10, padding: '12px 14px', background: '#fff' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                  <div><b>{formatSourceDisplayName(source, index)}</b></div>
                  <Space size={4}>
                    {source.preview_artifact?.id && <ArtifactFilterButton artifactId={source.preview_artifact.id} allowRerun={false} label="筛选验证样本" onApplied={result => setPreviewOverrides(current => ({ ...current, [source.preview_artifact.id]: result.rows || [] }))} />}
                    <Tag color={source.status === 'confirmed' ? 'green' : 'blue'}>{source.status === 'confirmed' ? 'SQL 实际取数' : '待 SQL 确认'}</Tag>
                    <Tag color={source.preview_status === 'ready' ? 'green' : source.preview_status === 'failed' ? 'default' : 'processing'}>{source.preview_status === 'ready' ? `样本已就绪（${sample.length} 行）` : source.preview_status === 'failed' ? '样本暂不可用' : source.preview_status === 'restricted' ? '无预览权限' : '正在准备样本'}</Tag>
                  </Space>
                </div>
                <div style={{ marginTop: 5, fontSize: 12, color: '#667085' }}>{source.reason || '正在根据问题和数据口径核对该来源的实际用途。'}</div>
                {sample.length > 0 ? <div style={{ marginTop: 10 }}><Input size="small" value={query} onChange={event => setFilters(current => ({ ...current, [source.id || index]: event.target.value }))} placeholder="搜索当前验证样本（不影响最终查询结果）" allowClear /><DataPreview rows={rows} emptyText="当前样本中没有匹配的数据。" /></div>
                  : source.preview_status === 'pending' && <div style={{ marginTop: 10, fontSize: 12, color: '#667085' }}>安全样本正在并行准备，无需等待后续 SQL 生成或总结完成。</div>}
              </section>;
            })}
          </div>
        },
        {
          key: 'trajectory', label: '执行轨迹', children: <LiveActivityFeed entries={activityFeed} active={active} expanded sqlDraft={sqlDraft} />
        }
      ]} />
    </div>
  </Modal>;
};

const SourceDiscoveryPanel = ({ sources = [], onInterrupt, interrupting = false }) => {
  const [filters, setFilters] = useState({});
  if (!sources.length) return null;
  return (
    <section style={{ marginBottom: 14, padding: '14px 16px', border: '1px solid #d6e4ff', background: 'linear-gradient(135deg, #f7fbff 0%, #fff 55%)', borderRadius: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center' }}>
        <div>
          <StepHeading number="①" label="关联来源与验证样本" color="#0958d9" style={{ marginBottom: 3 }} />
          <div style={{ fontSize: 12, color: '#667085', marginTop: 3 }}>先查看 Agent 正在依据哪些业务表推理。样本仅用于核对数据口径与合理性，不参与最终结果筛选。</div>
        </div>
        {onInterrupt && (
          <Button size="small" danger icon={<StopOutlined />} loading={interrupting} onClick={onInterrupt}>
            中断后续分析
          </Button>
        )}
      </div>
      <div style={{ display: 'grid', gap: 7, marginTop: 8 }}>
        {sources.map((source, index) => (
          <div key={source.id || source.source_key || index} style={{ background: '#fff', border: '1px solid #e6f4ff', borderRadius: 9, padding: '10px 12px' }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>
              {formatSourceDisplayName(source, index)}
              <Tag color={source.status === 'confirmed' ? 'green' : source.status === 'not_used' ? 'default' : 'blue'} style={{ marginLeft: 7, fontSize: 11 }}>
                {source.status === 'confirmed' ? 'SQL 已确认' : source.status === 'not_used' ? '精选但未使用' : source.usage?.selection === 'fallback' ? 'RAG 降级结果'
                      : source.usage?.selection === 'rag_candidate' ? 'RAG 候选' : 'LLM 精选'}
              </Tag>
            </div>
            <div style={{ marginTop: 3, fontSize: 12, color: '#667085' }}>{source.reason || '与当前问题相关，正在验证实际用途。'}</div>
            <div style={{ marginTop: 7, fontSize: 12, color: source.preview_status === 'ready' ? '#237804' : '#8c8c8c' }}>
              验证样本：{source.preview_status === 'ready'
                ? (source.preview_artifact?.preview?.length ? '已就绪（前 20 行）' : '已就绪，当前租户范围内无样本行')
                : source.preview_status === 'failed' ? '暂不可用'
                  : source.preview_status === 'restricted' ? '当前角色无预览权限'
                    : '正在准备…'}
            </div>
            {source.preview_artifact?.preview?.length > 0 && (() => {
              const query = filters[source.id || index] || '';
              const rows = source.preview_artifact.preview.filter(row => !query || Object.values(row).some(value => String(value ?? '').toLowerCase().includes(query.toLowerCase())));
              return <div style={{ marginTop: 8 }}>
                <Input size="small" value={query} onChange={event => setFilters(current => ({ ...current, [source.id || index]: event.target.value }))} placeholder="仅筛选本表验证样本，不影响最终结果" allowClear />
                <DataPreview rows={rows} emptyText="没有匹配的验证样本。" />
              </div>;
            })()}
          </div>
        ))}
      </div>
    </section>
  );
};

const LiveActivityFeed = ({ entries = [], active = false, expanded = false }) => {
  if (!entries.length) return null;
  const visibleEntries = expanded ? entries : entries.slice(-4);
  return <div style={{ width: '100%', marginTop: 10, padding: '10px 12px', borderLeft: '3px solid #69b1ff', background: '#f6faff', borderRadius: '0 8px 8px 0' }}>
    <div style={{ fontSize: 12, fontWeight: 650, color: '#175cd3' }}>{active ? 'Agent 正在推进分析' : '本次 Agent 执行轨迹'}</div>
    <div style={{ marginTop: 5, display: 'grid', gap: 4 }}>
      {visibleEntries.map((entry, index) => {
        const parts = String(entry).split(' · ').filter(Boolean);
        return <div key={`${entry}-${index}`} style={{ color: '#475467', fontSize: 12, lineHeight: 1.55, display: 'flex', gap: 7, alignItems: 'flex-start' }}>
          <span style={{ paddingTop: 2 }}>{index === visibleEntries.length - 1 && active ? <Spin size="small" /> : <CheckCircleOutlined style={{ color: '#52c41a' }} />}</span>
          <span>{parts.map((part, partIndex) => <React.Fragment key={`${part}-${partIndex}`}>
            {partIndex > 0 && <br />}{part}
          </React.Fragment>)}</span>
        </div>;
      })}
    </div>
    
  </div>;
};

const AnalysisWaitingStatus = ({ startedAt, sources = [], tasks = [], sqlDraft, canViewSql = false, onInterrupt, interrupting = false }) => {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  useEffect(() => {
    const parsedStart = typeof startedAt === 'number' ? startedAt : Date.parse(startedAt || '');
    const start = Number.isFinite(parsedStart) ? parsedStart : Date.now();
    const update = () => setElapsedSeconds(Math.max(0, Math.floor((Date.now() - start) / 1000)));
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);

  const readyCount = sources.filter(source => source.preview_status === 'ready').length;
  return <div style={{ width: '100%', marginTop: 10, padding: '11px 12px', border: '1px solid #bae0ff', background: '#f8fbff', borderRadius: 9 }}>
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
      <div style={{ fontSize: 12, color: '#475467' }}>
        已处理 {elapsedSeconds} 秒{sources.length ? ` · 已筛选 ${sources.length} 个相关来源 · ${readyCount} 个样本就绪` : ' · 正在检索业务规则与相关表结构'}
      </div>
      {onInterrupt && <Button size="small" danger icon={<StopOutlined />} loading={interrupting} onClick={onInterrupt}>停止后续分析</Button>}
    </div>
    {tasks.length > 0 && <div style={{ marginTop: 9 }}><QueryTaskList tasks={tasks} compact /></div>}
    {canViewSql && sqlDraft && <details style={{ marginTop: 9 }}>
      <summary style={{ cursor: 'pointer', color: '#175cd3', fontSize: 12 }}>查看 SQL 草稿（安全校验中）</summary>
      <pre style={{ margin: '7px 0 0', maxHeight: 180, overflow: 'auto', padding: 8, background: '#fff', borderRadius: 6, fontSize: 11 }}>{sqlDraft}</pre>
    </details>}
    {elapsedSeconds >= 20 && <div style={{ marginTop: 9, fontSize: 12, color: '#667085' }}>
      表结构检索、来源样本准备、SQL 生成与安全校验正在并行执行；来源一旦列出即可点击查看，查询结果也会先于文字总结展示。
    </div>}
    {elapsedSeconds >= 50 && <div style={{ marginTop: 7, padding: '7px 9px', background: '#fffbe6', borderRadius: 6, fontSize: 12, color: '#8c6d1f' }}>
      本次耗时较长，通常正在等待模型生成、SQL 修复重试或数据库执行。连接仍保持活跃，可继续查看已就绪样本，也可停止后续分析并保留已有结果。
    </div>}
  </div>;
};

const AgentReportCard = ({ status, report, artifactRefs = [], verification, claims = [], thinking = '' }) => {
  if (!status && !report) return null;
  if (status === 'generating') {
    return <div style={{ marginTop: 12, padding: '12px 14px', border: '1px solid #d9f0ff', background: '#f0f7ff', borderRadius: 8 }}>
      <Space><Spin size="small" /><b>Agent 正在综合各个数据结果…</b></Space>
      <div style={{ marginTop: 5, fontSize: 12, color: '#667085' }}>数据已经可以独立查看和筛选；报告生成不会阻塞这些操作。</div>
      {thinking && <div style={{ marginTop: 10, borderTop: '1px dashed #91caff', paddingTop: 10 }}><DeepThink thoughtText={thinking} defaultExpanded /></div>}
      {report && <div className="markdown-body" style={{ marginTop: 10, paddingTop: 10, borderTop: '1px dashed #91caff' }}><Markdown>{report}</Markdown></div>}
    </div>;
  }
  if (status === 'failed') {
    return <div style={{ marginTop: 12, padding: '10px 12px', border: '1px solid #ffe58f', background: '#fffbe6', borderRadius: 8, fontSize: 13, color: '#ad6800' }}>
      综合报告暂未生成，已完成的数据结果不受影响。
    </div>;
  }
  if (status === 'stale') {
    return <div style={{ marginTop: 12, padding: '10px 12px', border: '1px solid #ffe58f', background: '#fffbe6', borderRadius: 8, fontSize: 13, color: '#ad6800' }}>
      当前表格已应用新的筛选条件；下方报告仍基于筛选前的数据版本。
    </div>;
  }
  const linkedReport = (report || '').replace(/\[结果(\d+)\]/g, (label, number) => {
    const artifact = artifactRefs[Number(number) - 1];
    return artifact?.id ? `[${label}](#artifact-${artifact.id})` : label;
  });
  const verifiedCount = claims.filter(claim => claim.verified).length;
  const focusEvidence = (event, evidence) => {
    event.preventDefault();
    const detail = {
      artifactId: evidence.artifact_id,
      rowIndex: evidence.row_index ?? null,
      fieldId: evidence.field_id ?? null,
    };
    window.sessionStorage.setItem('analysis-evidence-focus', JSON.stringify(detail));
    window.dispatchEvent(new CustomEvent('analysis-focus-evidence', {
      detail
    }));
    document.getElementById(`artifact-${evidence.artifact_id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };
  return <div style={{ marginTop: 12, padding: '14px 16px', border: '1px solid #b7eb8f', background: '#fcfff8', borderRadius: 8 }}>
    <div style={{ fontWeight: 600, color: '#237804', marginBottom: 8 }}>Agent 综合分析报告</div>
    {verification && <div style={{ marginBottom: 8, fontSize: 12, color: verification.unverified_numeric_claim_count > 0 ? '#ad6800' : '#3f6600' }}>
      证据核验：{verifiedCount}/{claims.length} 条数字结论已定位到结果字段或可复算聚合
    </div>}
    {verification?.layers?.length > 0 && <details style={{ marginBottom: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 12, color: '#4b5563' }}>查看四层核验结果</summary>
      <div style={{ display: 'grid', gap: 8, marginTop: 8 }}>
        {verification.layers.map(layer => <div key={layer.id} style={{ padding: '7px 9px', background: '#fff', border: '1px solid #e5e7eb', borderRadius: 6 }}>
          <div style={{ fontSize: 12, fontWeight: 600 }}>{layer.label}</div>
          {(layer.checks || []).map(check => <div key={check.id} style={{ marginTop: 4, fontSize: 11, color: check.status === 'failed' ? '#cf1322' : check.status === 'warning' ? '#ad6800' : check.status === 'passed' ? '#3f6600' : '#667085' }}>
            {check.status === 'passed' ? '✓' : check.status === 'failed' ? '✕' : check.status === 'warning' ? '⚠' : '—'} {check.label}：{check.detail}
          </div>)}
        </div>)}
      </div>
    </details>}
    {thinking && <div style={{ marginBottom: 8 }}><DeepThink thoughtText={thinking} /></div>}
    <div className="markdown-body"><Markdown>{linkedReport}</Markdown></div>
    {claims.length > 0 && <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: 'pointer', fontSize: 12, color: '#4b5563' }}>查看数字结论与证据定位</summary>
      <div style={{ display: 'grid', gap: 7, marginTop: 8 }}>
        {claims.map((claim, index) => <div key={claim.id || index} style={{ padding: 8, borderRadius: 6, background: '#fff', border: '1px solid #e5e7eb', fontSize: 12 }}>
          <div>{claim.verified ? '✓' : '⚠'} {claim.text} <span style={{ color: '#8c8c8c' }}>· {claim.type || 'fact'} · 置信度 {Math.round((claim.confidence || 0) * 100)}%</span></div>
          {claim.evidence?.length > 0 ? <div style={{ marginTop: 4, color: '#667085' }}>
            {claim.evidence.slice(0, 5).map((evidence, evidenceIndex) => <span key={evidenceIndex} style={{ marginRight: 10 }}>
              <a href={`#artifact-${evidence.artifact_id}`} onClick={event => focusEvidence(event, evidence)}>
                {evidence.kind === 'cell'
                  ? `第 ${(evidence.row_index ?? 0) + 1} 行 · ${evidence.field_id}`
                  : `${evidence.field_id || '结果'} · ${evidence.operation}`}
              </a>
            </span>)}
          </div> : <div style={{ marginTop: 4, color: '#ad6800' }}>尚未找到可程序复算的字段或聚合证据。</div>}
        </div>)}
      </div>
    </details>}
  </div>;
};

const RecoveryRequiredCard = ({ onResume, loading = false }) => (
  <div style={{ marginTop: 12, padding: '10px 12px', border: '1px solid #ffe58f', background: '#fffbe6', borderRadius: 8 }}>
    <div style={{ fontWeight: 600, color: '#ad6800' }}>上次执行因服务重启或执行器中断而停止</div>
    <div style={{ marginTop: 4, fontSize: 12, color: '#8c6d1f' }}>已完成的数据仍可查看。恢复会创建独立分支，不覆盖原结果。</div>
    <Button size="small" type="primary" loading={loading} style={{ marginTop: 8 }} onClick={onResume}>恢复未完成分析</Button>
  </div>
);

const TERMINAL_ANALYSIS_STATUSES = new Set([
  'COMPLETED', 'COMPLETED_DATA_ONLY', 'FAILED', 'CANCELLED', 'INTERRUPTED', 'RECOVERY_REQUIRED'
]);

const EvidenceSummary = ({ evidence }) => {
  if (!evidence) return null;
  const sources = Array.isArray(evidence.sources) ? evidence.sources.filter(Boolean) : [];
  const items = [
    evidence.row_count !== undefined && `返回 ${evidence.row_count} 条`,
    evidence.is_truncated && '结果可能受返回上限影响',
    evidence.elapsed_time !== undefined && `查询耗时 ${Number(evidence.elapsed_time).toFixed(2)} 秒`,
    sources.length && `来源：${sources.join('、')}`,
  ].filter(Boolean);
  if (!items.length) return null;
  return <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 8, background: evidence.is_truncated ? '#fffbe6' : '#f6ffed', border: `1px solid ${evidence.is_truncated ? '#ffe58f' : '#b7eb8f'}`, color: evidence.is_truncated ? '#8c6d1f' : '#237804', fontSize: 12, lineHeight: 1.6 }}>
    <b>数据凭证</b><span style={{ margin: '0 6px', color: '#98a2b3' }}>·</span>{items.join(' · ')}
  </div>;
};

const ClarificationCard = ({ prompt, question, onPrepare }) => (
  <div style={{ marginTop: 10, padding: '10px 12px', border: '1px solid #91caff', background: '#f0f7ff', borderRadius: 8 }}>
    <div style={{ fontWeight: 600, color: '#0958d9' }}>需要您确认后再查询</div>
    <div style={{ marginTop: 4, fontSize: 13, color: '#334155', lineHeight: 1.6 }}>{prompt}</div>
    <Button size="small" type="primary" style={{ marginTop: 8 }} onClick={() => onPrepare(`${question || ''}${question ? '\n' : ''}补充条件：`)}>补充查询条件</Button>
  </div>
);

const formatAgentTrajectory = (trajectory = {}) => {
  const target = trajectory.target || '推进分析';
  const evidence = trajectory.evidence || '';
  const decision = trajectory.decision || '';
  const nextStep = trajectory.next_step || '';
  return [
    `目标：${target}`,
    evidence && `证据：${evidence}`,
    decision && `决策：${decision}`,
    nextStep && `下一步：${nextStep}`,
  ].filter(Boolean).join(' · ');
};

const mergeRunSnapshot = (item, snapshot) => {
  const artifacts = snapshot.artifacts || [];
  const resultArtifacts = artifacts.filter(artifact => artifact.artifact_type !== 'source_preview');
  const adaptiveArtifacts = resultArtifacts.filter(artifact => artifact.source?.adaptive);
  const primaryArtifacts = resultArtifacts.filter(artifact => !artifact.source?.adaptive);
  const sourceSnapshot = snapshot.sources || [];
  const sourceVerificationFinished = sourceSnapshot.some(source => source.status === 'confirmed' || source.status === 'not_used');
  const sources = sourceSnapshot
    .filter(source => !sourceVerificationFinished || source.status === 'confirmed')
    .map(source => ({
      ...source,
      preview_artifact: artifacts.find(artifact => artifact.id === source.preview_artifact_id) || null
    }));
  const trajectory = (snapshot.events || [])
    .filter(event => event.event_type === 'agent_trajectory')
    .map(event => formatAgentTrajectory(event.payload || {}));
  const latestReport = (snapshot.reports || []).slice(-1)[0];
  const stepTasks = snapshot.steps?.length ? snapshot.steps.map(step => ({
    id: step.id,
    title: step.title,
    status: step.status === 'COMPLETED' ? 'done' : step.status === 'FAILED' ? 'error' : step.status === 'STALE' ? 'stale' : step.status === 'SKIPPED' ? 'skipped' : step.status === 'CANCELLED_BY_USER' ? 'cancelled' : step.status === 'RUNNING' ? 'running' : 'pending',
    details: [step.status === 'COMPLETED'
      ? `已完成${step.row_count === undefined || step.row_count === null ? '' : `，返回 ${step.row_count} 条`}`
      : step.safe_error_message || (step.status === 'RUNNING' ? '正在执行此步骤…' : step.status === 'CANCELLED_BY_USER' ? '用户已中断，该步骤未执行' : '待上游步骤完成')]
  })) : item.query_tasks;
  return {
    ...item,
    run_snapshot_loaded: true,
    analysis_status: snapshot.status,
    analysis_event_seq: snapshot.event_seq || item.analysis_event_seq || 0,
    analysis_sources: sources.length ? sources : item.analysis_sources,
    artifact_refs: resultArtifacts.map(artifact => ({
      id: artifact.id,
      artifact_type: artifact.artifact_type,
      version: artifact.version,
      row_count: artifact.row_count
    })),
    data: item.data || (primaryArtifacts.length === 1 ? (primaryArtifacts[0].data || primaryArtifacts[0].preview || []) : null),
    artifact_data_state: primaryArtifacts.length === 1 && !primaryArtifacts[0].data ? 'preview' : item.artifact_data_state,
    sub_results: item.sub_results?.length
      ? item.sub_results.map((sub, index) => {
          const step = snapshot.steps?.find(candidate => candidate.logical_key === `subtask:${sub.id}`);
          const artifact = primaryArtifacts.find(candidate => candidate.step_id === step?.id) || primaryArtifacts[index];
          return {
            ...sub,
            data: artifact?.data || artifact?.preview || sub.data,
            artifact_id: artifact?.id || sub.artifact_id,
            artifact_ref: artifact ? { id: artifact.id, version: artifact.version, row_count: artifact.row_count } : sub.artifact_ref,
            artifact_data_state: artifact && !artifact.data ? 'preview' : sub.artifact_data_state
          };
        })
      : (snapshot.mode === 'complex' ? primaryArtifacts.map((artifact, index) => ({
          id: index + 1,
          title: artifact.source?.title || `数据结果 ${index + 1}`,
          data: artifact.data || artifact.preview || [],
          artifact_id: artifact.id,
          artifact_ref: { id: artifact.id, version: artifact.version, row_count: artifact.row_count },
          artifact_data_state: artifact.data ? 'inline' : 'preview',
          chart_suggestion: 'table'
        })) : (item.sub_results || [])),
    adaptive_results: adaptiveArtifacts.length
      ? adaptiveArtifacts.map((artifact, index) => ({
          id: `adaptive-${index + 1}`,
          title: artifact.source?.title || `补充分析 ${index + 1}`,
          reason: artifact.source?.decision?.reason,
          data: artifact.data || artifact.preview || [],
          artifact_data_state: artifact.data ? 'inline' : 'preview',
          artifact_ref: { id: artifact.id, version: artifact.version, row_count: artifact.row_count }
        }))
      : item.adaptive_results,
    message: latestReport?.summary || item.message || (TERMINAL_ANALYSIS_STATUSES.has(snapshot.status)
      ? '分析任务已结束。'
      : '分析正在后台继续，页面刷新不会中断执行。'),
    report: latestReport || item.report,
    report_status: latestReport ? 'completed' : item.report_status,
    agent_report: latestReport?.sections?.length
      ? latestReport.sections.map(section => `## ${section.title}\n\n${section.content}`).join('\n\n')
      : item.agent_report,
    report_verification: latestReport?.verification || item.report_verification,
    report_claims: latestReport?.claims || item.report_claims,
    query_tasks: stepTasks,
    activity_feed: trajectory.length ? trajectory : item.activity_feed
  };
};

const InFlightAnalysis = ({ stream, onOpenValidation, onOpenSource }) => {
  if (!stream) return null;
  const steps = stream.analysisPlan?.steps || [];
  const results = Object.values(stream.subtasks || {}).sort((a, b) => Number(a.id) - Number(b.id));
  const adaptiveResults = stream.adaptiveResults || [];
  const dataIsAlreadyStable = Boolean(stream.dataReady);
  return (
    <div style={{ width: 'min(760px, 100%)', border: '1px solid #bae0ff', background: '#f0f7ff', borderRadius: 10, padding: '12px 14px' }}>
      {!dataIsAlreadyStable && <SourceValidationSummary sources={stream.sources || []} onOpen={onOpenValidation} onOpenSource={onOpenSource} />}
      {steps.length > 0 && <div>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#0958d9' }}>分析计划</div>
        <div style={{ display: 'grid', gap: 5, marginTop: 7 }}>
          {steps.map((step, index) => <div key={step.id ?? index} style={{ fontSize: 12, color: '#4b5563' }}>{index + 1}. <b>{step.title || step.label}</b>{step.detail ? `：${step.detail}` : ''}</div>)}
        </div>
      </div>}
      {dataIsAlreadyStable && <div style={{ marginTop: steps.length ? 12 : 0, fontSize: 12, color: '#667085' }}>数据已显示在上方，Agent 正在继续总结。</div>}
      {stream.adaptiveDecision && <div style={{ marginTop: 10, padding: '8px 10px', borderRadius: 7, background: '#fffbe6', color: '#8c6d1f', fontSize: 12 }}>
        <b>观察后的下一步：</b>{stream.adaptiveDecision.message || stream.adaptiveDecision.decision?.reason}
      </div>}
      {adaptiveResults.map(result => <div key={result.id} style={{ background: '#fff', marginTop: 8, padding: '9px 10px', borderRadius: 8, border: '1px solid #ffe58f' }}>
        <div style={{ fontSize: 13, fontWeight: 500 }}>{result.status === 'failed' ? '⚠' : '✓'} {result.title}</div>
        {result.status === 'failed'
          ? <div style={{ marginTop: 5, fontSize: 12, color: '#ad6800' }}>{result.message}</div>
          : <DataPreview rows={result.data || []} />}
      </div>)}
      {results.length > 0 && <div style={{ marginTop: steps.length ? 12 : 0 }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: '#0958d9' }}>中间结果</div>
        {results.map(result => <div key={result.id} style={{ background: '#fff', marginTop: 8, padding: '9px 10px', borderRadius: 8, border: '1px solid #d9f0ff' }}>
          <div style={{ fontSize: 13, fontWeight: 500 }}>{result.status === 'error' ? '⚠' : '✓'} {result.title} <span style={{ fontWeight: 400, color: '#888' }}>· {result.row_count || 0} 条</span></div>
          {result.error
            ? <div style={{ marginTop: 6, fontSize: 12, color: '#cf1322' }}>该步骤执行失败，系统将如实保留失败状态。</div>
            : result.artifact_ref
              ? <div style={{ marginTop: 6, fontSize: 12, color: '#667085' }}>已作为独立稳定结果卡显示。</div>
              : <DataPreview rows={result.data_preview || []} />}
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
 * @param {Array}           savedLlms       - 可用于本轮问答的 LLM 配置
 * @param {boolean}         canSwitchLlm    - 是否允许用户逐次切换模型
 * @param {Function}        onLlmChange     - 更新本轮所选模型
 * @param {Object}          currentUser     - 当前登录用户信息
 */
export default function MainWorkspace({
  currentDb,
  activeSessionId,
  messages: messageValue,
  setMessages,
  dashboards = [],
  setDashboards,
  targetMsgId,
  setTargetMsgId,
  contextLen,
  canViewSql,
  canEditSql,
  myLlmId,
  savedLlms = [],
  canSwitchLlm = false,
  onLlmChange,
  currentUser,
  onUpdateSessionTitle
}) {
  // Cloud sessions created by older clients or an interrupted functional
  // update can contain a non-array value. Keep the workspace renderable and
  // let the next valid update repair the session instead of blanking the page.
  const messages = useMemo(() => Array.isArray(messageValue) ? messageValue : [], [messageValue]);
  const [analysisCapabilities, setAnalysisCapabilities] = useState(null);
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

  const requestAutomaticReport = async (systemMessage, question) => {
    // 追问结果本身的 message 已包含分析，无需再叠加自动综合报告（避免多一次 LLM 往返）。
    if (systemMessage.mode === 'result_analysis') return;
    const artifactIds = (systemMessage.artifact_refs || []).map(item => item.id).filter(Boolean);
    if (!systemMessage.analysis_run_id || !artifactIds.length || analysisCapabilities?.auto_report === false) return;
    setMessages(current => current.map(item => item.id === systemMessage.id
      ? { ...item, report_status: 'generating' }
      : item));
    try {
      const token = localStorage.getItem('accessToken');
      const response = await fetch(`${API_BASE}/api/analyze/stream`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {})
        },
        body: JSON.stringify({
          query: question,
          data: systemMessage.mode === 'complex' ? [] : (systemMessage.data || []),
          sub_results: systemMessage.mode === 'complex' ? (systemMessage.sub_results || []) : [],
          llm_id: myLlmId,
          analysis_run_id: systemMessage.analysis_run_id,
          artifact_ids: artifactIds,
          automatic: true
        })
      });
      if (!response.ok || !response.body) {
        let detail = `HTTP ${response.status}`;
        try { detail = (await response.json()).detail || detail; } catch { /* response may not be JSON */ }
        throw new Error(detail);
      }
      const reader = response.body.getReader();
      let reportText = '';
      let thinkingText = '';
      for await (const rawEvent of readSseEvents(reader)) {
        const event = toUiStreamEvent(rawEvent);
        if (event.type === 'report_delta') {
            reportText += event.data?.delta || '';
            setMessages(current => current.map(item => item.id === systemMessage.id
              ? { ...item, report_status: 'generating', agent_report: reportText }
              : item));
        } else if (event.type === 'thinking_delta') {
            thinkingText += event.data?.delta || '';
            setMessages(current => current.map(item => item.id === systemMessage.id
              ? { ...item, report_status: 'generating', report_thinking: thinkingText }
              : item));
        } else if (event.type === 'done') {
            reportText = event.data?.analysis || reportText;
            setMessages(current => current.map(item => item.id === systemMessage.id ? {
              ...item,
              report_status: 'completed',
              agent_report: reportText,
              report_id: event.data?.report_id,
              report_verification: event.data?.report_verification,
              report_claims: event.data?.report_claims || []
            } : item));
        } else if (event.type === 'error') {
          throw new Error(event.message || '报告生成暂未完成');
        }
      }
    } catch (error) {
      console.warn('自动综合报告生成失败', error);
      setMessages(current => current.map(item => item.id === systemMessage.id
        ? { ...item, report_status: 'failed' }
        : item));
    }
  };

  /**
   * 回答完成后异步生成会话标题（问题概述），fire-and-forget，
   * 不占用问答主链路耗时；失败时静默忽略，侧边栏保留即时占位标题。
   */
  const summarizeSessionTitle = (question, sessionId) => {
    if (!sessionId || !question?.trim() || typeof onUpdateSessionTitle !== 'function') return;
    axios.post(`${API_BASE}/api/sessions/${sessionId}/title`, { question })
      .then(response => onUpdateSessionTitle(sessionId, response.data?.title))
      .catch(() => { /* 标题生成失败不影响主流程 */ });
  };

  const [dynamicSuggestions, setDynamicSuggestions] = useState([]);
  const [loadingSuggestions, setLoadingSuggestions] = useState(false);
  const [, setLoadingTextMap] = useState({});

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
  }, [messages.length, currentDb, myLlmId, activeSessionId, currentUser?.tenant_id]);

  const [inputValue, setInputValue] = useState('');
  const [loadingMap, setLoadingMap] = useState({});
  const [queryTaskMap, setQueryTaskMap] = useState({});
  const [streamAnalysisMap, setStreamAnalysisMap] = useState({});
  const [validationWorkspaceMessageId, setValidationWorkspaceMessageId] = useState(null);
  const [validationWorkspaceSourceId, setValidationWorkspaceSourceId] = useState(null);
  const currentLoading = loadingMap[activeSessionId] || false;
  const activeStream = streamAnalysisMap[activeSessionId];
  const hasDurableInFlightCard = Boolean(
    activeStream?.runId
    && messages.some(item => item.id === `analysis-${activeStream.runId}`)
  );
  const messagesEndRef = useRef(null);
  const abortControllerRef = useRef(null);
  const recoveredRunIdsRef = useRef(new Set());
  const durableRunFollowersRef = useRef(new Map());
  const discoveredRunSessionsRef = useRef(new Set());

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
  const [feedbackPromptMsgId, setFeedbackPromptMsgId] = useState(null);
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [isRefreshingSugg, setIsRefreshingSugg] = useState(false);

  useEffect(() => {
    let cancelled = false;
    axios.get(`${API_BASE}/api/analysis-capabilities`)
      .then(response => {
        if (!cancelled) setAnalysisCapabilities(response.data || null);
      })
      .catch(() => {
        if (!cancelled) setAnalysisCapabilities(null);
      });
    return () => { cancelled = true; };
  }, [currentUser?.tenant_id]);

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

  // 后端将同一轮内所有模型调用（输入 + 输出）汇总到 token_usage。
  // 它反映用户本轮消耗，不表示某次调用的模型上下文窗口占用。
  const latestTokenUsage = [...messages].reverse().find(message =>
    message.role === 'system' && message.token_usage && Number.isFinite(Number(message.token_usage.total))
  )?.token_usage;
  const latestTotalTokens = Number(latestTokenUsage?.total) || 0;
  const latestUsageEstimated = Boolean(latestTokenUsage?.estimated);
  const formatTokenCount = value => new Intl.NumberFormat('zh-CN').format(Number(value) || 0);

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
  }, [messages.length, targetMsgId]);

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
  }, [targetMsgId, setTargetMsgId]);

  // Discover runs that were created just before a tab crashed or before the
  // lightweight placeholder finished syncing to the session message list.
  useEffect(() => {
    const sessionKey = String(activeSessionId || '');
    if (!sessionKey || discoveredRunSessionsRef.current.has(sessionKey)) return;
    discoveredRunSessionsRef.current.add(sessionKey);
    axios.get(`${API_BASE}/api/analysis-runs`, { params: { session_id: sessionKey, limit: 50 } })
      .then(response => {
        const recoverable = (response.data || []).filter(run =>
          !TERMINAL_ANALYSIS_STATUSES.has(run.status) || run.status === 'RECOVERY_REQUIRED'
        );
        if (!recoverable.length) return;
        setMessages(current => {
          const known = new Set(current.map(item => item.analysis_run_id).filter(Boolean));
          const missing = recoverable.filter(run => !known.has(run.run_id)).map(run => ({
            id: `analysis-${run.run_id}`,
            role: 'system',
            type: 'analysis_run',
            analysis_run_id: run.run_id,
            analysis_status: run.status,
            analysis_event_seq: run.event_seq || 0,
            run_snapshot_loaded: false,
            message: run.status === 'RECOVERY_REQUIRED'
              ? '检测到一个可恢复的分析任务，已完成结果仍保留。'
              : '已找回正在后台执行的分析任务，正在恢复最新进度…',
            createdAt: run.created_at
          }));
          return missing.length ? [...current, ...missing] : current;
        });
      })
      .catch(error => console.warn('暂时无法发现会话中的未完成分析任务', error));
  }, [activeSessionId, setMessages]);

  // Restore durable artifacts after refresh or cross-device session loading.
  // The chat message stays lightweight; the run snapshot is authoritative.
  useEffect(() => {
    const pendingMessages = messages.filter(item =>
      item.role === 'system'
      && item.analysis_run_id
      && !item.run_snapshot_loaded
      && !recoveredRunIdsRef.current.has(item.analysis_run_id)
    );
    if (!pendingMessages.length) return;
    let cancelled = false;
    pendingMessages.forEach(item => recoveredRunIdsRef.current.add(item.analysis_run_id));

    Promise.all(pendingMessages.map(async item => {
      try {
        const response = await axios.get(`${API_BASE}/api/analysis-runs/${item.analysis_run_id}`);
        return [item.id, response.data];
      } catch (error) {
        console.warn(`恢复分析任务 ${item.analysis_run_id} 失败`, error);
        return [item.id, null];
      }
    })).then(results => {
      if (cancelled) return;
      const snapshots = new Map(results.filter(([, snapshot]) => snapshot));
      if (!snapshots.size) return;
      setMessages(messages.map(item => {
        const snapshot = snapshots.get(item.id);
        return snapshot ? mergeRunSnapshot(item, snapshot) : item;
      }));
    });
    return () => { cancelled = true; };
  }, [messages, setMessages]);

  // A refreshed page resumes from the durable event sequence instead of
  // treating the first recovered snapshot as a frozen final result.
  useEffect(() => {
    const candidates = messages.filter(item =>
      item.role === 'system'
      && item.analysis_run_id
      && item.run_snapshot_loaded
      && !TERMINAL_ANALYSIS_STATUSES.has(item.analysis_status)
      && !Object.values(streamAnalysisMap).some(stream => stream?.runId === item.analysis_run_id)
      && !durableRunFollowersRef.current.has(item.analysis_run_id)
    );
    candidates.forEach(item => {
      const controller = new AbortController();
      durableRunFollowersRef.current.set(item.analysis_run_id, controller);
      const follow = async () => {
        let cursor = Number(item.analysis_event_seq || 0);
        const token = localStorage.getItem('accessToken');
        let snapshotTimer = null;
        let snapshotDirty = false;
        let terminalSnapshotSeen = false;
        const refreshSnapshot = async () => {
          snapshotDirty = false;
          const snapshotResponse = await axios.get(`${API_BASE}/api/analysis-runs/${item.analysis_run_id}`);
          const snapshot = snapshotResponse.data;
          setMessages(current => current.map(messageItem => messageItem.id === item.id
            ? mergeRunSnapshot(messageItem, snapshot)
            : messageItem));
          terminalSnapshotSeen = TERMINAL_ANALYSIS_STATUSES.has(snapshot.status);
          if (terminalSnapshotSeen) controller.abort();
        };
        const scheduleSnapshot = () => {
          snapshotDirty = true;
          if (snapshotTimer !== null) return;
          snapshotTimer = window.setTimeout(async () => {
            snapshotTimer = null;
            try {
              await refreshSnapshot();
            } catch (error) {
              if (!controller.signal.aborted) console.warn(`合并恢复快照失败 ${item.analysis_run_id}`, error);
            }
            if (snapshotDirty && !controller.signal.aborted) scheduleSnapshot();
          }, 300);
        };
        try {
          while (!controller.signal.aborted) {
            const response = await fetch(`${API_BASE}/api/analysis-runs/${item.analysis_run_id}/events?after_seq=${cursor}`, {
              headers: token ? { Authorization: `Bearer ${token}` } : {},
              signal: controller.signal
            });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const reader = response.body.getReader();
            for await (const event of readSseEvents(reader)) {
              if (controller.signal.aborted) break;
              cursor = Math.max(cursor, Number(event.__sse?.id || event.seq || 0) || cursor);
              scheduleSnapshot();
            }
            if (snapshotDirty && !terminalSnapshotSeen) {
              if (snapshotTimer !== null) window.clearTimeout(snapshotTimer);
              snapshotTimer = null;
              await refreshSnapshot();
            }
            if (terminalSnapshotSeen) return;
            if (!controller.signal.aborted) await new Promise(resolve => window.setTimeout(resolve, 800));
          }
        } catch (error) {
          if (error.name !== 'AbortError') {
            console.warn(`分析任务 ${item.analysis_run_id} 的恢复事件流中断，等待下次快照恢复`, error);
            setMessages(current => current.map(messageItem => messageItem.id === item.id
              ? { ...messageItem, recovery_connection_state: 'retrying' }
              : messageItem));
          }
        } finally {
          if (snapshotTimer !== null) window.clearTimeout(snapshotTimer);
          durableRunFollowersRef.current.delete(item.analysis_run_id);
        }
      };
      void follow();
    });
  }, [messages, setMessages, streamAnalysisMap]);

  useEffect(() => () => {
    durableRunFollowersRef.current.forEach(controller => controller.abort());
    durableRunFollowersRef.current.clear();
  }, []);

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
  const handleSend = async (text = null, historyOverride = null, isForced = false, precreatedRunId = null) => {
    const query = text || inputValue;
    if (!query.trim()) return;

    // A feedback prompt only applies to the answer that just completed.
    setFeedbackPromptMsgId(null);

    const currentHistory = historyOverride !== null && Array.isArray(historyOverride) ? historyOverride : messages;
    const now = Date.now();
    const newMessages = [...currentHistory, { id: now, role: 'user', content: query, createdAt: now }];

    setMessages(newMessages);
    setInputValue('');

    const reqSessionId = activeSessionId;
    setLoadingMap(prev => ({ ...prev, [reqSessionId]: true }));

    // SSE 动态进度文本
    setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "正在连接 AI 引擎…" }));
    let currentQueryTasks = createInitialQueryTasks();
    let currentAnalysis = { runId: precreatedRunId, sources: [], analysisPlan: null, subtasks: {}, dataReady: null, adaptiveDecision: null, adaptiveResults: [], interrupting: false, sqlDraft: null };
    let durableMessageId = precreatedRunId ? `analysis-${precreatedRunId}` : null;
    let streamMessageId = durableMessageId || `analysis-stream-${now}`;
    const persistRunPlaceholder = runId => {
      durableMessageId = `analysis-${runId}`;
      streamMessageId = durableMessageId;
      setMessages(current => {
        if (current.some(item => item.analysis_run_id === runId)) return current;
        return [...current, {
          id: durableMessageId,
          role: 'system',
          type: 'analysis_run',
          analysis_run_id: runId,
          analysis_status: 'CREATED',
          run_snapshot_loaded: false,
          message: '正在理解问题并查找相关数据。',
          activity_feed: ['已创建可恢复任务，正在连接数据源。'],
          query_tasks: currentQueryTasks,
          createdAt: Date.now()
        }];
      });
    };
    const appendActivity = activity => {
      if (!activity) return;
      setMessages(current => current.map(item => item.id === streamMessageId
        ? {
          ...item,
          activity_feed: [...(item.activity_feed || []).filter(entry => entry !== activity), activity].slice(-8),
          query_tasks: currentQueryTasks
        }
        : item));
    };
    setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
    setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    abortControllerRef.current = new AbortController();

    try {
      try {
        let effectiveCapabilities = analysisCapabilities;
        if (!precreatedRunId && !effectiveCapabilities) {
          try {
            const capabilityResponse = await axios.get(`${API_BASE}/api/analysis-capabilities`);
            effectiveCapabilities = capabilityResponse.data || { analysis_run_enabled: false };
            setAnalysisCapabilities(effectiveCapabilities);
          } catch {
            effectiveCapabilities = { analysis_run_enabled: false, auto_report: false };
          }
        }
        if (precreatedRunId) {
          persistRunPlaceholder(precreatedRunId);
          setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "重试分支已创建，正在重新执行该步骤…" }));
        } else if (effectiveCapabilities?.analysis_run_enabled === false) {
          setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "正在使用兼容问答链路分析…" }));
        } else {
          setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: "正在创建可恢复的分析任务…" }));
          const runResponse = await axios.post(`${API_BASE}/api/analysis-runs`, {
            session_id: String(reqSessionId),
            db_id: currentDb,
            question: query,
            history_refs: currentHistory.slice(-contextLen).map(m => String(m.id)).filter(Boolean),
            llm_id: myLlmId,
            reasoning_mode: 'auto',
            idempotency_key: typeof globalThis.crypto?.randomUUID === 'function'
              ? globalThis.crypto.randomUUID()
              : `${reqSessionId}-${now}`
          });
          currentAnalysis = { ...currentAnalysis, runId: runResponse.data.run_id };
          persistRunPlaceholder(runResponse.data.run_id);
          setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
        }
      } catch (runError) {
        // Compatibility fallback: a durable run improves recovery but must not
        // prevent the user from querying while the feature is rolling out.
        console.warn('创建持久化分析任务失败，继续使用兼容链路', runError);
      }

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
          force_refresh: isForced,
          analysis_run_id: currentAnalysis.runId
        }),
        signal: abortControllerRef.current.signal
      });

      if (!response.ok) {
        let errMsg = `HTTP ${response.status}`;
        try {
          const errJson = await response.json();
          errMsg = errJson.detail || errMsg;
        } catch {
          // Keep the HTTP status when the server did not return JSON.
        }
        throw new Error(errMsg);
      }

      // 所有问答事件均由共享 SSE 迭代器按完整 block 读取。
      const reader = response.body.getReader();
      let doneReceived = false;
      const applyStageEvent = (event) => {
        if ((event.stage === 'sql_draft' || event.stage === 'sql_validation') && event.detail?.sql) {
          currentAnalysis = { ...currentAnalysis, sqlDraft: event.detail.sql };
          setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
          setMessages(current => current.map(item => item.id === streamMessageId
            ? { ...item, sql_draft: event.detail.sql }
            : item));
        }
        currentQueryTasks = mergeQueryTaskEvent(currentQueryTasks, event);
        setQueryTaskMap(prev => ({ ...prev, [reqSessionId]: currentQueryTasks }));
        if (event.msg) {
          setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: event.msg }));
          appendActivity(event.msg);
        }
      };

      for await (const rawEvent of readSseEvents(reader)) {
        try {
          const event = toUiStreamEvent(rawEvent);
          if (event.type === 'progress' || event.type === 'task') {
            applyStageEvent(event);
          } else if (event.type === 'heartbeat') {
              // Heartbeats keep the transport alive; the latest business-stage
              // message remains visible until a real task update arrives.
          } else if (event.type === 'agent_trajectory') {
              const summary = formatAgentTrajectory(event.data || {});
              setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: (event.data || {}).next_step || (event.data || {}).target || 'Agent 正在根据当前证据决定下一步…' }));
              appendActivity(summary);
            } else if (event.type === 'analysis_plan') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              currentAnalysis = reduced.analysis;
              setStreamAnalysisMap(prev => ({
                ...prev,
                [reqSessionId]: currentAnalysis
              }));
            } else if (event.type === 'sources_discovered') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              const { payload } = reduced;
              currentAnalysis = reduced.analysis;
              setLoadingTextMap(prev => ({
                ...prev,
                [reqSessionId]: payload.message || '已找到相关数据，系统正在继续分析…'
              }));
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
              setMessages(current => current.map(item => item.id === streamMessageId
                ? {
                  ...item,
                  message: payload.message || item.message,
                  analysis_sources: currentAnalysis.sources,
                  analysis_status: 'DISCOVERING_SOURCES',
                  query_tasks: currentQueryTasks
                }
                : item));
            } else if (event.type === 'source_preview_ready') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              currentAnalysis = reduced.analysis;
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
              // A stable result card may already have been rendered while the
              // preview query was finishing. Keep that card's source snapshot
              // in sync, otherwise the delivered preview remains invisible.
              setMessages(current => current.map(item => item.id === streamMessageId
                ? { ...item, analysis_sources: currentAnalysis.sources }
                : item));
            } else if (event.type === 'sources_verified') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              const { payload } = reduced;
              currentAnalysis = reduced.analysis;
              setLoadingTextMap(prev => ({
                ...prev,
                [reqSessionId]: payload.message || '已核对实际取数来源，正在整理结果…'
              }));
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
              setMessages(current => current.map(item => item.id === streamMessageId
                ? {
                  ...item,
                  message: payload.message || item.message,
                  analysis_sources: currentAnalysis.sources,
                  query_tasks: currentQueryTasks
                }
                : item));
            } else if (event.type === 'subtask_result') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              currentAnalysis = reduced.analysis;
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
              const subtaskItems = Object.values(currentAnalysis.subtasks || {}).sort((a, b) => Number(a.id) - Number(b.id));
              const stableComplexMessage = {
                id: streamMessageId,
                role: 'system',
                type: 'analysis_run',
                title: '多维度分析结果',
                message: `已返回 ${subtaskItems.filter(item => !item.error).length} 个中间结果，Agent 正在继续综合分析…`,
                mode: 'complex',
                sub_results: subtaskItems,
                artifact_refs: subtaskItems.map(item => item.artifact_ref).filter(Boolean),
                analysis_run_id: currentAnalysis.runId,
                analysis_sources: currentAnalysis.sources,
                sql_draft: currentAnalysis.sqlDraft,
                analysis_plan: currentAnalysis.analysisPlan,
                analysis_status: 'DATA_READY',
                run_snapshot_loaded: true,
                query_tasks: currentQueryTasks
              };
              setMessages(current => current.some(item => item.id === stableComplexMessage.id)
                ? current.map(item => item.id === stableComplexMessage.id ? { ...item, ...stableComplexMessage } : item)
                : [...current, stableComplexMessage]);
            } else if (event.type === 'data_ready') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              const { payload, resource: stableData } = reduced;
              const previewRows = stableData.data;
              currentAnalysis = reduced.analysis;
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
              const stableDataMessage = {
                id: streamMessageId,
                role: 'system',
                type: 'analysis_run',
                title: payload.title || '查询结果',
                message: '数据已就绪，可立即查看、筛选或切换图表；Agent 正在继续总结。',
                data: previewRows,
                artifact_data_state: stableData.artifact_data_state,
                chart_suggestion: payload.chart_suggestion || 'table',
                logic_plan: payload.logic_plan,
                verification: payload.verification,
                evidence_summary: payload.evidence_summary,
                artifact_refs: payload.artifact_ref ? [payload.artifact_ref] : [],
                analysis_run_id: currentAnalysis.runId,
                analysis_sources: currentAnalysis.sources,
                sql_draft: currentAnalysis.sqlDraft,
                analysis_status: 'DATA_READY',
                run_snapshot_loaded: true,
                query_tasks: currentQueryTasks
              };
              setMessages(current => current.some(item => item.id === stableDataMessage.id)
                ? current.map(item => item.id === stableDataMessage.id ? { ...item, ...stableDataMessage } : item)
                : [...current, stableDataMessage]);
            } else if (event.type === 'analysis_decision') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              const { payload } = reduced;
              currentAnalysis = reduced.analysis;
              setLoadingTextMap(prev => ({ ...prev, [reqSessionId]: payload.message || '首批数据已观察完成，正在决定下一步…' }));
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
            } else if (event.type === 'adaptive_result') {
              const reduced = reduceAnalysisResource(currentAnalysis, event);
              currentAnalysis = reduced.analysis;
              setStreamAnalysisMap(prev => ({ ...prev, [reqSessionId]: currentAnalysis }));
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
                total_elapsed_time,
                matched_rules,
                sql_generation_prompt,
                thought_process,
                token_usage,
                sub_results,
                mode,
                logic_plan,
                verification,
                adaptive_results,
                artifact_refs,
                standalone_question,
                query_summary,
                context_resolution,
                result_analysis,
                performance,
                error,
                clarification_required: clarificationRequired
              } = data;
              const requiresClarification = Boolean(
                clarificationRequired || context_resolution?.action === 'clarify'
              );

              const finalSystemMessage = {
                id: streamMessageId,
                role: 'system',
                title: title,
                message: replyMsg,
                sql: sql,
                error: error || null,
                data: Array.isArray(resultData) ? resultData : currentAnalysis.dataReady?.data || null,
                artifact_data_state: Array.isArray(resultData) ? 'inline' : currentAnalysis.dataReady?.artifact_data_state,
                chart_suggestion: chart_suggestion,
                suggestions: suggestions,
                actual_model: actual_model,
                total_elapsed_time: total_elapsed_time,
                performance: performance || null,
                matched_rules: Array.isArray(matched_rules) ? matched_rules : [],
                sql_generation_prompt: sql_generation_prompt || '',
                thought_process: thought_process,
                standalone_question: standalone_question || query,
                query_summary: query_summary || logic_plan?.summary || '',
                context_resolution: context_resolution || null,
                token_usage: token_usage || null,
                result_analysis: result_analysis || null,
                clarification_required: requiresClarification,
                evidence_summary: data.evidence_summary || currentAnalysis.dataReady?.evidence_summary,
                tokens: token_usage?.ai,
                sub_results: (sub_results || []).map((sub) => ({
                  ...sub,
                  data: sub.data || sub.data_preview || currentAnalysis.subtasks[sub.id]?.data || [],
                  artifact_id: sub.artifact_id || sub.artifact_ref?.id || currentAnalysis.subtasks[sub.id]?.artifact_id,
                  artifact_ref: sub.artifact_ref || currentAnalysis.subtasks[sub.id]?.artifact_ref,
                  artifact_data_state: sub.artifact_ref || currentAnalysis.subtasks[sub.id]?.artifact_ref ? 'preview' : 'inline',
                  logic_plan: currentAnalysis.subtasks[sub.id]?.logic_plan,
                  verification: currentAnalysis.subtasks[sub.id]?.verification
                })),
                mode: mode || 'simple',
                logic_plan: logic_plan,
                verification: verification,
                adaptive_results: adaptive_results || currentAnalysis.adaptiveResults || [],
                analysis_plan: currentAnalysis.analysisPlan,
                analysis_run_id: currentAnalysis.runId,
                analysis_sources: requiresClarification ? [] : currentAnalysis.sources,
                sql_draft: currentAnalysis.sqlDraft,
                artifact_refs: artifact_refs || [],
                query_tasks: currentQueryTasks,
                analysis_status: data.interrupted ? 'INTERRUPTED' : 'COMPLETED',
                run_snapshot_loaded: true
              };
              setMessages(current => {
                const withUsage = current.map(messageItem => messageItem.id === now
                  ? { ...messageItem, tokens: token_usage?.user }
                  : messageItem);
                const existingIndex = withUsage.findIndex(messageItem => messageItem.id === streamMessageId);
                if (existingIndex < 0) return [...withUsage, finalSystemMessage];
                return withUsage.map((messageItem, index) => index === existingIndex
                  ? { ...messageItem, ...finalSystemMessage }
                  : messageItem);
              });
              if ((artifact_refs || []).length > 0) {
                void requestAutomaticReport(finalSystemMessage, query);
              }
              // Only completed, actionable answers request feedback.  Errors,
              // user interruptions and clarification turns are deliberately
              // excluded so they cannot become knowledge-base memories.
              const shouldPromptFeedback = Boolean(String(replyMsg || '').trim())
                && !data.error
                && !data.interrupted
                && context_resolution?.action !== 'clarify';
              if (shouldPromptFeedback) {
                setFeedbackPromptMsgId(streamMessageId);
              }
              // 回答完成后异步生成会话标题（问题概述），不占用问答时间
              void summarizeSessionTitle(query, reqSessionId);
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

      if (!doneReceived) {
        throw new Error('连接意外中断，未收到完整结果');
      }
    } catch (error) {
      if (error.name === 'AbortError' || axios.isCancel(error)) {
        currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, true);
        const interruptedMessage = {
          id: streamMessageId,
          role: 'system',
          title: '分析已中断',
          message: `已停止后续分析，停止前完成的数据仍保留在下方。`,
          analysis_run_id: currentAnalysis.runId,
          analysis_sources: currentAnalysis.sources,
          data: currentAnalysis.dataReady?.data || null,
          sub_results: Object.values(currentAnalysis.subtasks || {}),
          chart_suggestion: currentAnalysis.dataReady?.chart_suggestion || 'table',
          query_tasks: currentQueryTasks,
          analysis_status: 'INTERRUPTED'
        };
        setMessages(current => current.some(item => item.id === streamMessageId)
          ? current.map(item => item.id === streamMessageId ? { ...item, ...interruptedMessage } : item)
          : [...current, interruptedMessage]);
      } else {
        currentQueryTasks = finishRunningQueryTasks(currentQueryTasks, true);
        const failedMessage = {
          id: streamMessageId,
          role: 'system',
          message: `请求失败: ${error.message}`,
          analysis_run_id: currentAnalysis.runId,
          analysis_status: currentAnalysis.runId ? 'RUNNING' : 'FAILED',
          recovery_connection_state: currentAnalysis.runId ? 'retrying' : undefined,
          query_tasks: currentQueryTasks
        };
        setMessages(current => current.some(item => item.id === streamMessageId)
          ? current.map(item => item.id === streamMessageId ? { ...item, ...failedMessage } : item)
          : [...current, failedMessage]);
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

  const handleRetryAnalysisStep = async (runId, task) => {
    const retryKey = typeof globalThis.crypto?.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : `${runId}-${task.id}-${Date.now()}`;
    const hide = message.loading('正在创建独立重试分支…', 0);
    try {
      const response = await axios.post(`${API_BASE}/api/analysis-runs/${runId}/steps/${task.id}/retry`, {
        reason: '用户从步骤状态卡发起单独重试',
        idempotency_key: retryKey
      });
      hide();
      message.info(response.data.message || '重试分支已创建');
      await handleSend(response.data.question, null, true, response.data.run_id);
    } catch (error) {
      hide();
      message.error(error.response?.data?.detail || '暂时无法重试该步骤');
    }
  };

  const handleSkipAnalysisStep = async (runId, task) => {
    const hide = message.loading('正在跳过该步骤…', 0);
    try {
      const response = await axios.post(`${API_BASE}/api/analysis-runs/${runId}/steps/${task.id}/skip`);
      const snapshotResponse = await axios.get(`${API_BASE}/api/analysis-runs/${runId}`);
      setMessages(current => current.map(item => item.analysis_run_id === runId
        ? mergeRunSnapshot(item, snapshotResponse.data)
        : item));
      message.info(response.data.message || '已跳过该步骤');
    } catch (error) {
      message.error(error.response?.data?.detail || '暂时无法跳过该步骤');
    } finally {
      hide();
    }
  };

  const handleResumeAnalysisRun = async (runId) => {
    setMessages(current => current.map(item => item.analysis_run_id === runId ? { ...item, resume_loading: true } : item));
    try {
      const idempotencyKey = typeof globalThis.crypto?.randomUUID === 'function'
        ? globalThis.crypto.randomUUID()
        : `${runId}-resume-${Date.now()}`;
      const response = await axios.post(`${API_BASE}/api/analysis-runs/${runId}/resume`, {
        reason: '用户从恢复状态卡继续未完成分析',
        idempotency_key: idempotencyKey
      });
      message.info(response.data.message || '恢复分支已创建');
      await handleSend(response.data.question, null, true, response.data.run_id);
    } catch (error) {
      message.error(error.response?.data?.detail || '暂时无法恢复该分析');
    } finally {
      setMessages(current => current.map(item => item.analysis_run_id === runId ? { ...item, resume_loading: false } : item));
    }
  };

  const handleFilterRecompute = async recomputeRun => {
    if (!recomputeRun?.run_id || !recomputeRun?.question) return;
    await handleSend(recomputeRun.question, null, true, recomputeRun.run_id);
  };

  const handleInterruptAnalysis = async () => {
    const stream = streamAnalysisMap[activeSessionId];
    if (!stream?.runId || stream.interrupting) return;
    setStreamAnalysisMap(prev => ({
      ...prev,
      [activeSessionId]: { ...(prev[activeSessionId] || {}), interrupting: true }
    }));
    setLoadingTextMap(prev => ({
      ...prev,
      [activeSessionId]: '正在停止后续查询；已完成的数据会保留…'
    }));
    try {
      const response = await axios.post(`${API_BASE}/api/analysis-runs/${stream.runId}/interrupt`, {
        reason: '用户在查看关联数据或中间结果后主动中断',
        rejected_source_ids: []
      });
      message.info(response.data.message || '后续分析已中断');
      // Stop waiting on the compatibility SSE request immediately. The durable
      // run has already recorded the interruption and preserved completed data.
      abortControllerRef.current?.abort();
    } catch (error) {
      setStreamAnalysisMap(prev => ({
        ...prev,
        [activeSessionId]: { ...(prev[activeSessionId] || {}), interrupting: false }
      }));
      setLoadingTextMap(prev => ({
        ...prev,
        [activeSessionId]: '中断请求未成功，分析仍在继续…'
      }));
      message.error(`中断失败：${error.response?.data?.detail || error.message}`);
    }
  };

  /**
   * 手动停止正在进行的 AI 生成（通过 AbortController 取消 fetch）。
   */
  const handleStop = async () => {
    // A browser abort only stops rendering. Durable runs must also be stopped
    // server-side so that the label "停止本次分析" is truthful.
    if (activeStream?.runId) {
      setLoadingTextMap(prev => ({ ...prev, [activeSessionId]: '正在停止后续分析；已完成的数据会保留…' }));
      try {
        await axios.post(`${API_BASE}/api/analysis-runs/${activeStream.runId}/interrupt`, {
          reason: '用户主动停止本次分析',
          rejected_source_ids: []
        });
      } catch (error) {
        message.warning(`后端停止请求未确认：${error.response?.data?.detail || error.message}`);
      }
    }
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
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
    } catch {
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
    const isComplex = systemMsg.mode === 'complex' && systemMsg.sub_results?.length > 0;
    if (!isComplex && (!systemMsg.data || systemMsg.data.length === 0)) {
      return message.warning("当前没有可供分析的数据！");
    }

    const analysisQuery = isComplex
      ? "请结合业务背景，对上方的多维度数据结果进行深度总结与分析。"
      : "请结合业务背景，对上方的数据结果进行深度总结与分析。";
    const userMsgId = Date.now();
    const newMessages = [...messages, { id: userMsgId, role: 'user', content: analysisQuery, createdAt: userMsgId }];
    setMessages(newMessages);
    setLoadingMap(prev => ({ ...prev, [activeSessionId]: true }));
    setLoadingTextMap(prev => ({
      ...prev,
      [activeSessionId]: isComplex
        ? `数据已就绪，AI 正在综合 ${systemMsg.sub_results.length} 个结果…`
        : `数据已就绪，AI 正在分析 ${systemMsg.data.length} 条结果…`
    }));

    // The endpoint is currently a single HTTP response. Keep the user informed
    // when model generation takes longer than expected instead of looking stuck.
    const slowHintTimer = window.setTimeout(() => {
      setLoadingTextMap(prev => ({
        ...prev,
        [activeSessionId]: "AI 仍在核对各项数据并组织报告，请稍候…"
      }));
    }, 6000);

    try {
      const response = await axios.post(`${API_BASE}/api/analyze`, {
        query: userMsg?.content || analysisQuery,
        data: isComplex ? [] : systemMsg.data,
        llm_id: myLlmId,
        sub_results: isComplex ? systemMsg.sub_results : [],
        analysis_run_id: systemMsg.analysis_run_id,
        artifact_ids: (systemMsg.artifact_refs || []).map(item => item.id).filter(Boolean),
        automatic: false
      });

      const finalMessages = newMessages.map(m =>
        m.id === userMsgId ? { ...m, tokens: response.data.token_usage?.user } : m
      );
      setMessages([...finalMessages, {
        id: Date.now() + 1,
        role: 'system',
        title: 'AI 深度分析报告',
        message: response.data.analysis || response.data.insight || response.data.message || '分析已完成，但未生成可展示内容。',
        actual_model: response.data.actual_model,
        tokens: response.data.token_usage?.ai,
        analysis_source_msg_id: systemMsgId
      }]);
    } catch (error) {
      setMessages([...newMessages, {
        id: Date.now() + 1,
        role: 'system',
        message: `AI 数据洞察生成失败：${error.response?.data?.detail || error.message}`
      }]);
    } finally {
      window.clearTimeout(slowHintTimer);
      setLoadingMap(prev => ({ ...prev, [activeSessionId]: false }));
      setLoadingTextMap(prev => ({ ...prev, [activeSessionId]: '' }));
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
      const logicSteps = Array.isArray(systemMsg.logic_plan?.steps)
        ? systemMsg.logic_plan.steps
          .map(step => [step?.label, step?.detail].filter(Boolean).join('：'))
          .filter(Boolean)
          .join('；')
        : '';
      const feedbackResponse = await axios.post(`${API_BASE}/api/answer_feedback`, {
        username: currentUser?.username || 'default_user',
        query: userMsg.content || userMsg.message || '',
        answer: systemMsg.message || systemMsg.content || '',
        sql: systemMsg.sql || null,
        feedback_type: feedbackType,
        feedback_reason: feedbackReason.trim() || null,
        business_logic: logicSteps || systemMsg.logic_plan?.summary || systemMsg.query_summary || '',
        result_summary: systemMsg.result_analysis?.summary || systemMsg.message || systemMsg.content || '',
        analysis_run_id: systemMsg.analysis_run_id || null,
        mode: systemMsg.mode || null
      });
      if (feedbackType === 'like') {
        if (feedbackResponse.data?.knowledge_memory_saved === false) {
          message.warning('已点赞，但知识库暂未写入成功，系统会保留本次反馈记录。');
        } else if (feedbackResponse.data?.knowledge_memory_reused) {
          message.success('已点赞，该业务知识已存在于知识库中。');
        } else if (Number(feedbackResponse.data?.knowledge_item_count || 0) === 0) {
          message.success('已点赞；本次未提炼出可长期复用的业务知识。');
        } else {
          message.success('已点赞，已将确认的业务知识和通用逻辑记入知识库。');
        }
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

  const closeFeedbackPrompt = () => {
    setFeedbackPromptMsgId(null);
  };

  const handlePromptLike = async () => {
    if (!feedbackPromptMsgId) return;
    setSubmittingFeedback(true);
    try {
      const success = await handleAnswerFeedback(feedbackPromptMsgId, 'like');
      if (success) closeFeedbackPrompt();
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handlePromptDislike = () => {
    if (!feedbackPromptMsgId) return;
    const targetMsg = messages.find(msg => msg.id === feedbackPromptMsgId);
    setDislikeMsgId(feedbackPromptMsgId);
    setDislikeReason(targetMsg?.feedback_reason || '');
    closeFeedbackPrompt();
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
            <h2 style={{ fontSize: '24px', fontWeight: 600, color: '#1f2937', marginBottom: '24px', letterSpacing: '1px' }}>
              今天想探索什么业务数据？
            </h2>

            {/* 能力亮点区 */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '12px', width: '100%', maxWidth: '800px', marginBottom: '30px' }}>
              {[
                { icon: '🤖', title: '自然语言取数', desc: '对话即查询，自动生成 SQL' },
                { icon: '📊', title: '智能图表', desc: '柱状 / 折线 / 饼图一键切换' },
                { icon: '🎯', title: '结果筛选', desc: '无需重查即可按条件过滤' },
                { icon: '📌', title: '看板沉淀', desc: '图表一键推送到共享看板' },
              ].map(feature => (
                <div
                  key={feature.title}
                  style={{
                    display: 'flex', flexDirection: 'column', alignItems: 'center', textAlign: 'center',
                    padding: '16px 12px', background: '#fff', border: '1px solid #e5e7eb', borderRadius: '12px',
                    transition: 'all 0.2s'
                  }}
                  onMouseEnter={e => { e.currentTarget.style.borderColor = '#1677ff'; e.currentTarget.style.boxShadow = '0 4px 12px rgba(22,119,255,0.08)'; e.currentTarget.style.transform = 'translateY(-2px)'; }}
                  onMouseLeave={e => { e.currentTarget.style.borderColor = '#e5e7eb'; e.currentTarget.style.boxShadow = 'none'; e.currentTarget.style.transform = 'translateY(0)'; }}
                >
                  <span style={{ fontSize: '22px', marginBottom: 6 }}>{feature.icon}</span>
                  <span style={{ fontSize: '13px', fontWeight: 600, color: '#333' }}>{feature.title}</span>
                  <span style={{ fontSize: '12px', color: '#98a2b3', marginTop: 2 }}>{feature.desc}</span>
                </div>
              ))}
            </div>

            {/* 推荐问题区域 */}
            <div style={{ width: '100%', maxWidth: '800px' }}>

                {/* 头部：标题 + 刷新按钮 */}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', padding: '0 8px' }}>
                  <div style={{ fontSize: '15px', fontWeight: 600, color: '#333', display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ width: 4, height: 18, borderRadius: 2, background: 'linear-gradient(180deg, #faad14, #fa8c16)', display: 'inline-block' }} />
                    <span><BulbOutlined style={{ color: '#faad14', marginRight: 6 }} />AI 探索建议</span>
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
            const isAnalysisMessage = item.role === 'system' && (item.type === 'analysis_run' || item.analysis_run_id);
            const analysisIsTerminal = TERMINAL_ANALYSIS_STATUSES.has(item.analysis_status);
            const isActiveAnalysis = Boolean(isAnalysisMessage && !analysisIsTerminal && activeStream?.runId === item.analysis_run_id);
            const actionableTasks = (item.query_tasks || []).filter(task => task.status === 'error' || task.status === 'stale');
            const messageMatchedRules = Array.from(new Set(
              (
                Array.isArray(item.matched_rules) && item.matched_rules.length > 0
                  ? item.matched_rules
                  : (item.sub_results || []).flatMap(sub => Array.isArray(sub.matched_rules) ? sub.matched_rules : [])
              )
                .map(rule => String(rule || '').trim())
                .filter(Boolean)
            ));
            const messageSqlPrompt = item.sql_generation_prompt || (item.sub_results || [])
              .filter(sub => String(sub.sql_generation_prompt || '').trim())
              .map(sub => `【${sub.title || `子任务 ${sub.id}`}】\n${sub.sql_generation_prompt}`)
              .join('\n\n');
            const hasQueryResult = Boolean(
              String(item.sql || '').trim()
              || item.artifact_refs?.length
              || (Array.isArray(item.data) && item.data.length > 0)
            );
            const hasConclusion = Boolean(String(item.message || '').trim())
              && !item.clarification_required
              && item.context_resolution?.action !== 'clarify';
            const hasElapsedTime = item.total_elapsed_time !== undefined && item.total_elapsed_time !== null;
            return (
              <div key={item.id || index} id={`msg-${item.id}`} className={`message-wrapper ${item.role}`} style={{ display: 'flex', marginBottom: '24px', flexDirection: item.role === 'user' ? 'row-reverse' : 'row' }}>
                <div className="avatar" style={{
                  width: '40px', height: '40px', borderRadius: '50%',
                  background: item.role === 'user'
                    ? 'linear-gradient(135deg, #1677ff 0%, #0958d9 100%)'
                    : 'linear-gradient(135deg, #52c41a 0%, #389e0d 100%)',
                  color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: '20px', flexShrink: 0,
                  margin: item.role === 'user' ? '0 0 0 16px' : '0 16px 0 0',
                  boxShadow: item.role === 'user'
                    ? '0 3px 10px rgba(22,119,255,0.28)'
                    : '0 3px 10px rgba(82,196,26,0.25)'
                }}>
                  {item.role === 'user' ? <UserOutlined /> : <RobotOutlined />}
                </div>

                <div className="message-content" style={{ maxWidth: '80%', display: 'flex', flexDirection: 'column', alignItems: item.role === 'user' ? 'flex-end' : 'flex-start' }}>

                  {item.role === 'system' && item.mode === 'result_analysis' && (() => {
                    const opLabels = { sum: '求和', avg: '平均', min: '最小值', max: '最大值', count: '计数', top: 'TOP', distribution: '分布', open_analysis: '开放分析' };
                    const opType = item.result_analysis?.operation?.type;
                    return (
                      <Tag color="green" style={{ marginBottom: 6, fontSize: 12 }}>
                        ⚡ 基于上一轮结果{opLabels[opType] ? ` · ${opLabels[opType]}` : ''}（未重新查库）
                      </Tag>
                    );
                  })()}

                  <div style={{
                    position: 'relative',
                    backgroundColor: item.role === 'user' ? '#1677ff' : '#ffffff',
                    color: item.role === 'user' ? '#fff' : '#333',
                    border: item.role === 'user' ? 'none' : '1px solid #e8ecf1',
                    padding: item.tokens !== undefined ? '12px 16px 24px 16px' : '12px 16px',
                    borderRadius: '12px',
                    borderTopRightRadius: item.role === 'user' ? '2px' : '12px',
                    borderTopLeftRadius: item.role === 'user' ? '12px' : '2px',
                    fontSize: '15px',
                    lineHeight: '1.6',
                    boxShadow: item.role === 'user'
                      ? '0 2px 8px rgba(22,119,255,0.18)'
                      : '0 2px 8px rgba(0,0,0,0.05)'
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
                        {item.clarification_required
                          ? <div style={{ fontWeight: 600, color: '#1d2939' }}>{item.title || '需要确认业务口径'}</div>
                          : !isAnalysisMessage || !analysisIsTerminal
                            ? <Markdown>{item.message || item.content}</Markdown>
                            : <div style={{ fontWeight: 600, color: '#1d2939' }}>{item.title || '分析已完成'}</div>}
                        {item.analysis_status === 'RECOVERY_REQUIRED' && (
                          <RecoveryRequiredCard
                            loading={item.resume_loading}
                            onResume={() => handleResumeAnalysisRun(item.analysis_run_id)}
                          />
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

                  {item.role === 'system' && item.clarification_required && (
                    <ClarificationCard
                      prompt={item.message || '请补充必要的查询范围。'}
                      question={messages.slice(0, index).reverse().find(messageItem => messageItem.role === 'user')?.content}
                      onPrepare={value => setInputValue(value)}
                    />
                  )}

                  {item.role === 'system' && <EvidenceSummary evidence={item.evidence_summary} />}

                  {isActiveAnalysis && <AnalysisWaitingStatus
                    startedAt={item.createdAt}
                    sources={item.analysis_sources || []}
                    tasks={item.query_tasks || []}
                    sqlDraft={item.sql_draft}
                    canViewSql={canViewSql}
                    onInterrupt={handleInterruptAnalysis}
                    interrupting={Boolean(activeStream?.interrupting)}
                  />}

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

                  {item.role === 'system' && item.analysis_sources?.length > 0 && (
                    <div style={{ marginTop: 12, width: '100%' }}>
                      <SourceValidationSummary sources={item.analysis_sources} onOpen={() => { setValidationWorkspaceSourceId(null); setValidationWorkspaceMessageId(item.id); }} onOpenSource={sourceId => { setValidationWorkspaceSourceId(sourceId); setValidationWorkspaceMessageId(item.id); }} />
                    </div>
                  )}

                  {hasQueryResult && (
                    <section id={item.artifact_refs?.[0]?.id ? `artifact-${item.artifact_refs[0].id}` : undefined} style={{ marginTop: '12px', width: '100%', scrollMarginTop: 20, border: '1px solid #d9e2f2', borderRadius: 12, padding: 12, background: '#fff' }}>
                      <StepHeading number="②" label="查询结果" />
                      <ResultPanel
                        artifactId={item.artifact_refs?.[0]?.id}
                        artifactRowCount={item.artifact_refs?.[0]?.row_count}
                        hydrateFromArtifact={item.artifact_data_state === 'preview'}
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
                      <div style={{ marginTop: 8 }}>
                        <ArtifactFilterButton
                          artifactId={item.artifact_refs?.[0]?.id}
                          onRecompute={handleFilterRecompute}
                          onApplied={result => setMessages(current => current.map(messageItem => messageItem.id === item.id ? {
                            ...messageItem,
                            data: result.rows,
                            report_status: messageItem.agent_report ? 'stale' : messageItem.report_status,
                            artifact_refs: result.mode === 'rerun'
                              ? [{ ...(messageItem.artifact_refs?.[0] || {}), id: result.artifact_id, version: result.version, row_count: result.row_count }, ...(messageItem.artifact_refs || []).slice(1)]
                              : messageItem.artifact_refs
                          } : messageItem))}
                        />
                        <div style={{ marginTop: 5, color: '#98a2b3', fontSize: 11 }}>此操作会重新计算最终查询结果；数据验证工作区内的样本搜索不会改变这里的数据。</div>
                      </div>
                    </section>
                  )}

                  {isAnalysisMessage && analysisIsTerminal && hasConclusion && (
                    <section style={{ marginTop: 12, width: '100%', padding: '14px 16px', border: '1px solid #b7eb8f', background: '#f6ffed', borderRadius: 12 }}>
                      <StepHeading number="③" label="结论与解读" color="#237804" gradient="linear-gradient(135deg, #52c41a 0%, #389e0d 100%)" style={{ marginBottom: 6 }} />
                      <div className="markdown-body" style={{ color: '#1d2939', fontSize: 14, lineHeight: 1.7 }}><Markdown>{item.message}</Markdown></div>
                      {feedbackPromptMsgId === item.id && !item.feedback && (
                        <div style={{ marginTop: 14, padding: '12px 14px', borderRadius: 10, background: '#ffffff', border: '1px solid #d6e4ff' }}>
                          <div style={{ color: '#1d39c4', fontWeight: 600, fontSize: 13 }}>这次回答是否符合预期？</div>
                          <div style={{ marginTop: 6, color: '#475467', fontSize: 13, lineHeight: 1.7 }}>
                            点赞后，系统仅提炼可长期复用的业务知识与通用业务逻辑，不保存本次结果、明细或 SQL。
                          </div>
                          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
                            <Button size="small" onClick={closeFeedbackPrompt}>稍后再说</Button>
                            <Button size="small" danger icon={<DislikeOutlined />} onClick={handlePromptDislike}>点踩</Button>
                            <Button
                              size="small"
                              type="primary"
                              icon={<LikeOutlined />}
                              loading={submittingFeedback}
                              onClick={handlePromptLike}
                            >
                              点赞并记入知识库
                            </Button>
                          </div>
                        </div>
                      )}
                    </section>
                  )}

                  {item.role === 'system' && (
                    <div style={{ width: '100%' }}>
                      {actionableTasks.length > 0 && <div style={{ marginTop: 12 }}>
                        <QueryTaskList
                          tasks={actionableTasks}
                          compact
                          onRetry={item.run_snapshot_loaded && item.analysis_run_id
                            ? task => handleRetryAnalysisStep(item.analysis_run_id, task)
                            : null}
                          onSkip={item.run_snapshot_loaded && item.analysis_run_id
                            ? task => handleSkipAnalysisStep(item.analysis_run_id, task)
                            : null}
                        />
                      </div>}
                      <AgentReportCard
                        status={item.report_status}
                        report={item.agent_report}
                        artifactRefs={item.artifact_refs || []}
                        verification={item.report_verification}
                        claims={item.report_claims || []}
                        thinking={item.report_thinking || ''}
                      />
                    </div>
                  )}

                  {item.adaptive_results?.length > 0 && (
                    <div style={{ marginTop: 14, width: '100%' }}>
                      <div style={{ marginBottom: 8, fontSize: 13, color: '#8c6d1f' }}>🔎 观察首批结果后自动补充</div>
                      {item.adaptive_results.map((result, index) => {
                        const adaptiveArtifactId = result.artifact_ref?.id;
                        return <div
                          key={result.id || index}
                          id={adaptiveArtifactId ? `artifact-${adaptiveArtifactId}` : undefined}
                          style={{ marginTop: 8, padding: 12, border: '1px solid #ffe58f', borderRadius: 8, background: '#fffef7', scrollMarginTop: 20 }}
                        >
                          <div style={{ fontWeight: 600, marginBottom: 3 }}>{result.title || `补充结果 ${index + 1}`}</div>
                          {result.reason && <div style={{ fontSize: 12, color: '#8c6d1f', marginBottom: 8 }}>{result.reason}</div>}
                          {result.status === 'failed' ? (
                            <div style={{ fontSize: 13, color: '#ad6800' }}>{result.message || '补充分析未完成，首批结果不受影响。'}</div>
                          ) : <>
                            <ResultPanel
                              artifactId={adaptiveArtifactId}
                              artifactRowCount={result.artifact_ref?.row_count}
                              hydrateFromArtifact={Boolean(adaptiveArtifactId)}
                              data={result.data || result.data_preview || []}
                              chartType="table"
                              canViewSql={false}
                              canEditSql={false}
                              msgId={`${item.id}-adaptive-${index}`}
                            />
                            <div style={{ marginTop: 8 }}>
                              <ArtifactFilterButton
                                artifactId={adaptiveArtifactId}
                                onRecompute={handleFilterRecompute}
                                onApplied={filtered => setMessages(current => current.map(messageItem => messageItem.id === item.id ? {
                                  ...messageItem,
                                  report_status: messageItem.agent_report ? 'stale' : messageItem.report_status,
                                  adaptive_results: (messageItem.adaptive_results || []).map(child => child.id === result.id ? {
                                    ...child,
                                    data: filtered.rows,
                                    artifact_ref: filtered.mode === 'rerun' ? { ...child.artifact_ref, id: filtered.artifact_id, version: filtered.version } : child.artifact_ref
                                  } : child)
                                } : messageItem))}
                              />
                            </div>
                          </>}
                        </div>;
                      })}
                    </div>
                  )}

                  {/* 复杂问题多子结果渲染 */}
                  {item.sub_results?.length > 0 && (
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
                            <div id={sub.artifact_id ? `artifact-${sub.artifact_id}` : undefined} style={{ scrollMarginTop: 20 }}>
                            <ResultPanel
                              artifactId={sub.artifact_id}
                              artifactRowCount={sub.artifact_ref?.row_count}
                              hydrateFromArtifact={sub.artifact_data_state === 'preview'}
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
                            <div style={{ marginTop: 8 }}>
                              <ArtifactFilterButton
                                artifactId={sub.artifact_id}
                                onRecompute={handleFilterRecompute}
                                onApplied={result => setMessages(current => current.map(messageItem => messageItem.id === item.id ? {
                                  ...messageItem,
                                  report_status: messageItem.agent_report ? 'stale' : messageItem.report_status,
                                  sub_results: (messageItem.sub_results || []).map(child => child.id === sub.id ? {
                                    ...child,
                                    data: result.rows,
                                    artifact_id: result.mode === 'rerun' ? result.artifact_id : child.artifact_id
                                  } : child),
                                  artifact_refs: result.mode === 'rerun'
                                    ? (messageItem.artifact_refs || []).map(ref => ref.id === sub.artifact_id ? { ...ref, id: result.artifact_id, version: result.version, row_count: result.row_count } : ref)
                                    : messageItem.artifact_refs
                                } : messageItem))}
                              />
                            </div>
                            <LogicPlanCard logicPlan={sub.logic_plan} />
                            <VerificationCard verification={sub.verification} />
                            </div>
                          ),
                        }))}
                        style={{ background: '#fff', borderRadius: 8 }}
                      />
                    </div>
                  )}

                  {item.role === 'system' && item.analysis_run_id && item.artifact_refs?.length > 0 && (
                    <div style={{ marginTop: 10 }}>
                      <SaveAnalysisTemplateButton
                        runId={item.analysis_run_id}
                        defaultName={item.title ? `${item.title}分析模板` : '可复用分析模板'}
                        onSaved={template => setMessages(current => current.map(messageItem => messageItem.id === item.id
                          ? { ...messageItem, saved_template: template }
                          : messageItem))}
                      />
                      {item.saved_template && <Tag color="green" style={{ marginLeft: 8 }}>模板草稿已保存</Tag>}
                    </div>
                  )}

                  {item.role === 'system' && canViewSql && (
                    <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '12px', marginTop: '12px' }}>
                      {item.mode === 'complex' ? (
                        <>
                          {messageMatchedRules.length > 0 && <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '140px', overflowY: 'auto' }}>
                              {messageMatchedRules.join('\n')}
                            </div>
                          </div>}
                          {String(messageSqlPrompt || '').trim() && <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给 SQL 生成模型的 Prompt</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '220px', overflowY: 'auto' }}>
                              {messageSqlPrompt}
                            </div>
                          </div>}
                        </>
                      ) : (
                        <>
                          {messageMatchedRules.length > 0 && <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>命中规则</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '140px', overflowY: 'auto' }}>
                              {messageMatchedRules.join('\n')}
                            </div>
                          </div>}
                          {String(item.sql_generation_prompt || '').trim() && <div style={{ border: '1px solid #e5e7eb', borderRadius: '8px', padding: '10px 12px', background: '#fafafa' }}>
                            <div style={{ fontSize: '12px', color: '#666', marginBottom: '6px' }}>发送给 SQL 生成模型的 Prompt</div>
                            <div style={{ fontSize: '12px', color: '#333', lineHeight: '1.6', whiteSpace: 'pre-wrap', maxHeight: '220px', overflowY: 'auto' }}>
                              {item.sql_generation_prompt}
                            </div>
                          </div>}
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

                        </div>

                        {/* 右侧：模型防伪标签 + 总耗时 */}
                        {(item.actual_model || hasElapsedTime) && (
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                            {item.actual_model && (
                              <Tooltip title="此名称由 AI 提供商服务器真实返回，不可篡改">
                                <Tag
                                  color="cyan"
                                  style={{ border: 'none', background: '#e6fffc', color: '#08979c', fontSize: '12px', borderRadius: '4px', margin: 0 }}
                                >
                                  <VerifiedOutlined style={{ marginRight: '4px' }} />
                                  {item.actual_model}
                                </Tag>
                              </Tooltip>
                            )}

                            {hasElapsedTime && (
                              <Tooltip title={item.performance
                                ? `上下文 ${Math.round(item.performance.context_ms || 0)}ms · RAG ${Math.round(item.performance.rag_ms || 0)}ms · SQL管线 ${Math.round(item.performance.sql_pipeline_ms || 0)}ms · 总结 ${Math.round(item.performance.formatting_ms || 0)}ms`
                                : '从请求进入到答案返回的总耗时'}>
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
        {validationWorkspaceMessageId && (() => {
          const selectedMessage = validationWorkspaceMessageId === '__active_stream__' && activeStream
            ? {
              analysis_run_id: activeStream.runId,
              analysis_status: 'RUNNING',
              analysis_sources: activeStream.sources || [],
              activity_feed: [],
              sql_draft: activeStream.sqlDraft
            }
            : messages.find(item => item.id === validationWorkspaceMessageId);
          if (!selectedMessage) return null;
          const isActiveRun = validationWorkspaceMessageId === '__active_stream__'
            || Boolean(activeStream?.runId && activeStream.runId === selectedMessage.analysis_run_id);
          return <DataValidationWorkspace
            open
            onClose={() => { setValidationWorkspaceMessageId(null); setValidationWorkspaceSourceId(null); }}
            sources={selectedMessage.analysis_sources || []}
            activityFeed={selectedMessage.activity_feed || []}
            sqlDraft={canViewSql ? selectedMessage.sql_draft : null}
            runId={selectedMessage.analysis_run_id}
            active={Boolean(isActiveRun && !TERMINAL_ANALYSIS_STATUSES.has(selectedMessage.analysis_status))}
            onInterrupt={isActiveRun ? handleInterruptAnalysis : null}
            interrupting={Boolean(isActiveRun && activeStream?.interrupting)}
            focusSourceId={validationWorkspaceSourceId}
          />;
        })()}
        {currentLoading && !hasDurableInFlightCard && (
          <div style={{ display: 'flex', marginBottom: '24px' }}>
             <div style={{ width: '40px', height: '40px', borderRadius: '50%', backgroundColor: '#52c41a', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '20px', flexShrink: 0, marginRight: '16px' }}>
                <RobotOutlined />
             </div>
             <div style={{ padding: '12px 16px', borderRadius: '12px', backgroundColor: '#f5f7fa', display: 'flex', flexDirection: 'column', gap: 10 }}>
               <AnalysisWaitingStatus
                 sources={activeStream?.sources || []}
                 tasks={queryTaskMap[activeSessionId] || []}
                 sqlDraft={activeStream?.sqlDraft}
                 canViewSql={canViewSql}
                 onInterrupt={activeStream?.runId ? handleInterruptAnalysis : handleStop}
                 interrupting={Boolean(activeStream?.interrupting)}
               />
               <InFlightAnalysis
                 stream={activeStream}
                 onOpenValidation={() => {
                   setValidationWorkspaceSourceId(null);
                   setValidationWorkspaceMessageId(activeStream?.runId ? `analysis-${activeStream.runId}` : '__active_stream__');
                 }}
                 onOpenSource={sourceId => {
                   setValidationWorkspaceSourceId(sourceId);
                   setValidationWorkspaceMessageId(activeStream?.runId ? `analysis-${activeStream.runId}` : '__active_stream__');
                 }}
               />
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
          />

          {/* 底部工具栏：本轮 Token 用量 + 发送按钮 */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>

            {/* 左侧：最近一次问答的模型总消耗 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
              <TemplateLibraryButton
                currentDb={currentDb}
                sessionId={activeSessionId}
                disabled={currentLoading}
                onRun={(question, runId) => handleSend(question, null, false, runId)}
              />
              <Tooltip
                title={
                  <div>
                    <div><strong>本轮模型总消耗:</strong> {formatTokenCount(latestTotalTokens)} Tokens</div>
                    <div style={{ fontSize: '12px', color: '#ccc', marginTop: '4px' }}>
                      已统计调用的输入与输出合计，包含上下文消解、SQL 生成/重试和结果总结。
                      {latestUsageEstimated ? ' 当前为本地估算值。' : ''}
                    </div>
                  </div>
                }
                placement="topLeft"
              >
                <div style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '8px', padding: '4px 10px', background: '#f5f7fa', borderRadius: '20px', border: '1px solid #f0f0f0' }}>
                  <span style={{ fontSize: '13px', color: '#666', fontWeight: 500, fontFamily: 'monospace' }}>
                    本轮 {formatTokenCount(latestTotalTokens)} Tokens{latestUsageEstimated ? '（估算）' : ''}
                  </span>
                </div>
              </Tooltip>
            </div>

            {/* 右侧：发送/停止按钮 */}
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              {savedLlms.length > 0 && (
                <Tooltip title={canSwitchLlm ? '选择本次问答使用的模型' : '当前账号使用系统默认模型'}>
                  <Select
                    value={myLlmId || undefined}
                    onChange={onLlmChange}
                    disabled={!canSwitchLlm || currentLoading}
                    size="small"
                    popupMatchSelectWidth={false}
                    style={{ minWidth: 132 }}
                    options={savedLlms.map(llm => ({
                      label: llm.name || llm.model,
                      value: llm.id,
                    }))}
                  />
                </Tooltip>
              )}
              {currentLoading ? (
                <Button
                  danger
                  type="primary"
                  icon={<StopOutlined />}
                  onClick={handleStop}
                  style={{ borderRadius: '20px', padding: '0 20px', fontSize: '14px', background: '#ff4d4f' }}
                >
                  停止本次分析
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
