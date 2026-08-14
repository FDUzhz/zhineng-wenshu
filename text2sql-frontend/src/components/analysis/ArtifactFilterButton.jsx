import React, { useEffect, useMemo, useState } from 'react';
import { AutoComplete, Button, Checkbox, Modal, Select, Space, Tag, message } from 'antd';
import { FilterOutlined, PlusOutlined, DeleteOutlined } from '@ant-design/icons';
import axios from 'axios';
import API_BASE from '../../config';

const OPERATOR_LABELS = {
  eq: '等于', neq: '不等于', contains: '包含', in: '属于', not_in: '不属于',
  between: '介于', gt: '大于', gte: '大于等于', lt: '小于', lte: '小于等于',
  is_null: '为空', is_not_null: '不为空'
};

const emptyCondition = () => ({ field_id: undefined, operator: undefined, value: '' });

export default function ArtifactFilterButton({ artifactId, onApplied, onRecompute, allowRerun = true, label = '筛选结果' }) {
  const [open, setOpen] = useState(false);
  const [schema, setSchema] = useState([]);
  const [conditions, setConditions] = useState([emptyCondition()]);
  const [mode, setMode] = useState('view');
  const [loadingSchema, setLoadingSchema] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [recomputeDownstream, setRecomputeDownstream] = useState(false);
  const [optionState, setOptionState] = useState({});

  useEffect(() => {
    if (!open || !artifactId || schema.length) return;
    setLoadingSchema(true);
    axios.get(`${API_BASE}/api/artifacts/${artifactId}/filter-schema`)
      .then(response => setSchema(response.data.fields || []))
      .catch(error => message.error(error.response?.data?.detail || '暂时无法读取可筛选字段'))
      .finally(() => setLoadingSchema(false));
  }, [open, artifactId, schema.length]);

  const fieldMap = useMemo(() => Object.fromEntries(schema.map(field => [field.field_id, field])), [schema]);

  const updateCondition = (index, patch) => {
    setConditions(current => current.map((item, itemIndex) => {
      if (itemIndex !== index) return item;
      const next = { ...item, ...patch };
      if (Object.prototype.hasOwnProperty.call(patch, 'field_id')) {
        next.operator = undefined;
        next.value = '';
      }
      return next;
    }));
  };

  const loadOptions = async (index, fieldId, search = '') => {
    if (!fieldId) return;
    const requestKey = `${index}:${fieldId}:${search}`;
    setOptionState(current => ({ ...current, [index]: { ...(current[index] || {}), loading: true, requestKey } }));
    try {
      const response = await axios.get(`${API_BASE}/api/artifacts/${artifactId}/filter-options`, {
        params: { field_id: fieldId, search, offset: 0, limit: 50 }
      });
      setOptionState(current => {
        if (current[index]?.requestKey !== requestKey) return current;
        return {
          ...current,
          [index]: {
            loading: false,
            requestKey,
            options: (response.data.options || []).map(value => ({ label: String(value), value: String(value) })),
            hasMore: response.data.has_more
          }
        };
      });
    } catch {
      setOptionState(current => ({ ...current, [index]: { ...(current[index] || {}), loading: false, options: [] } }));
    }
  };

  const normalizeValue = condition => {
    const field = fieldMap[condition.field_id];
    if (['is_null', 'is_not_null'].includes(condition.operator)) return null;
    if (['in', 'not_in', 'between'].includes(condition.operator)) {
      return String(condition.value).split(',').map(value => value.trim()).filter(Boolean)
        .map(value => field?.logical_type === 'number' ? Number(value) : value);
    }
    return field?.logical_type === 'number' ? Number(condition.value) : condition.value;
  };

  const submit = async () => {
    const valid = conditions.filter(item => item.field_id && item.operator);
    if (!valid.length) {
      message.warning('请至少设置一个完整的筛选条件');
      return;
    }
    setSubmitting(true);
    const progress = mode === 'view' ? '正在筛选当前结果…' : '筛选条件已提交，正在重新查询数据…';
    message.loading({ content: progress, key: `filter-${artifactId}`, duration: 0 });
    try {
      const response = await axios.post(`${API_BASE}/api/artifacts/${artifactId}/filtered-views`, {
        filters: valid.map(item => ({ ...item, value: normalizeValue(item) })),
        mode,
        branch: true,
        recompute_downstream: mode === 'rerun' && recomputeDownstream,
        idempotency_key: mode === 'rerun' && recomputeDownstream
          ? (typeof globalThis.crypto?.randomUUID === 'function' ? globalThis.crypto.randomUUID() : `${artifactId}-${Date.now()}`)
          : null
      });
      onApplied?.(response.data);
      if (response.data.recompute_run) onRecompute?.(response.data.recompute_run);
      message.success({ content: response.data.message || '筛选完成', key: `filter-${artifactId}` });
      if (response.data.recompute_run) {
        message.info('已创建独立重算分支，正在按新筛选范围更新下游分析和报告。');
      } else if (response.data.downstream_impact?.length) {
        message.warning(`该筛选影响 ${response.data.downstream_impact.length} 个下游结果，已标记为需要重算。`);
      }
      setOpen(false);
    } catch (error) {
      message.error({ content: error.response?.data?.detail || '筛选未完成，请稍后重试', key: `filter-${artifactId}` });
    } finally {
      setSubmitting(false);
    }
  };

  if (!artifactId) return null;
  return <>
    <Button size="small" icon={<FilterOutlined />} onClick={() => setOpen(true)}>{label}</Button>
    <Modal
      title="筛选这个数据结果"
      open={open}
      onCancel={() => !submitting && setOpen(false)}
      onOk={submit}
      okText={mode === 'view' ? '立即筛选' : '重新查询'}
      cancelButtonProps={{ disabled: submitting }}
      confirmLoading={submitting}
      destroyOnClose={false}
    >
      <div style={{ color: '#667085', fontSize: 13, marginBottom: 12 }}>
        每个结果独立筛选，不会改动原始结果。{allowRerun ? '重新查询会保存为一个可追溯的新版本。' : '当前仅筛选已加载的脱敏样本，不会重新访问数据源。'}
      </div>
      <Space style={{ marginBottom: 14 }}>
        <Button type={mode === 'view' ? 'primary' : 'default'} onClick={() => setMode('view')}>当前结果筛选</Button>
        {allowRerun && <Button type={mode === 'rerun' ? 'primary' : 'default'} onClick={() => setMode('rerun')}>按条件重新查询</Button>}
        <Tag color={mode === 'view' ? 'green' : 'blue'}>{mode === 'view' ? '即时完成' : '覆盖完整数据'}</Tag>
      </Space>
      {mode === 'rerun' && (
        <div style={{ marginBottom: 14, padding: '10px 12px', background: '#f6f8ff', borderRadius: 8 }}>
          <Checkbox checked={recomputeDownstream} onChange={event => setRecomputeDownstream(event.target.checked)}>
            同步重新分析受影响的下游结果和报告
          </Checkbox>
          <div style={{ marginTop: 4, marginLeft: 24, color: '#667085', fontSize: 12 }}>
            将创建可追溯的新分支，原数据和原报告不会被覆盖。
          </div>
        </div>
      )}
      <div style={{ display: 'grid', gap: 10 }}>
        {conditions.map((condition, index) => {
          const field = fieldMap[condition.field_id];
          const noValue = ['is_null', 'is_not_null'].includes(condition.operator);
          return <div key={index} style={{ display: 'grid', gridTemplateColumns: '1fr 120px 1fr 28px', gap: 8 }}>
            <Select
              loading={loadingSchema}
              placeholder="选择字段"
              value={condition.field_id}
              options={schema.map(item => ({ label: item.label, value: item.field_id }))}
              onChange={value => {
                updateCondition(index, { field_id: value });
                loadOptions(index, value);
              }}
            />
            <Select
              placeholder="条件"
              value={condition.operator}
              options={(field?.operators || []).map(value => ({ label: OPERATOR_LABELS[value] || value, value }))}
              onChange={value => updateCondition(index, { operator: value })}
            />
            <AutoComplete
              disabled={noValue}
              value={condition.value}
              options={optionState[index]?.options || []}
              onFocus={() => loadOptions(index, condition.field_id)}
              onSearch={value => loadOptions(index, condition.field_id, value)}
              placeholder={['in', 'not_in', 'between'].includes(condition.operator) ? '用逗号分隔' : '输入筛选值'}
              onChange={value => updateCondition(index, { value })}
              notFoundContent={optionState[index]?.loading ? '正在读取可选值…' : null}
            />
            <Button type="text" danger icon={<DeleteOutlined />} disabled={conditions.length === 1} onClick={() => setConditions(items => items.filter((_, i) => i !== index))} />
          </div>;
        })}
      </div>
      <Button type="dashed" icon={<PlusOutlined />} style={{ marginTop: 12 }} disabled={conditions.length >= 12} onClick={() => setConditions(items => [...items, emptyCondition()])}>
        增加条件
      </Button>
    </Modal>
  </>;
}
