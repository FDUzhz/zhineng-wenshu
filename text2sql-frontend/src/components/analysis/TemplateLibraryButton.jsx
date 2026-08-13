import React, { useEffect, useState } from 'react';
import { Button, Empty, Input, Modal, Select, Space, Tag, message } from 'antd';
import { BookOutlined } from '@ant-design/icons';
import axios from 'axios';
import API_BASE from '../../config';

export default function TemplateLibraryButton({ currentDb, sessionId, disabled, onRun }) {
  const [open, setOpen] = useState(false);
  const [templates, setTemplates] = useState([]);
  const [templateId, setTemplateId] = useState();
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [versions, setVersions] = useState([]);
  const [managing, setManaging] = useState(false);

  const loadTemplates = async () => {
    const response = await axios.get(`${API_BASE}/api/analysis-templates`);
    setTemplates(response.data || []);
  };

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    loadTemplates()
      .catch(error => message.error(error.response?.data?.detail || '暂时无法读取分析模板'))
      .finally(() => setLoading(false));
  }, [open]);

  const selectTemplate = async value => {
    setTemplateId(value);
    setVersions([]);
    try {
      const response = await axios.get(`${API_BASE}/api/analysis-templates/${value}/versions`);
      setVersions(response.data || []);
    } catch (error) {
      message.error(error.response?.data?.detail || '暂时无法读取模板版本');
    }
  };

  const selectedTemplate = templates.find(item => item.id === templateId);

  const publish = async () => {
    if (!selectedTemplate?.can_publish) return;
    setManaging(true);
    try {
      const response = await axios.post(`${API_BASE}/api/analysis-templates/${templateId}/publish`);
      message.success(`模板 v${response.data.version} 已发布给当前租户`);
      await loadTemplates();
    } catch (error) {
      message.error(error.response?.data?.detail || '模板发布失败');
    } finally {
      setManaging(false);
    }
  };

  const archive = () => {
    if (!selectedTemplate?.can_manage) return;
    Modal.confirm({
      title: '归档这个分析模板？',
      content: '归档后将不再出现在模板库，已经生成的分析任务不受影响。',
      okText: '确认归档',
      okButtonProps: { danger: true },
      onOk: async () => {
        setManaging(true);
        try {
          await axios.post(`${API_BASE}/api/analysis-templates/${templateId}/archive`);
          message.success('模板已归档');
          setTemplateId(undefined);
          setVersions([]);
          await loadTemplates();
        } catch (error) {
          message.error(error.response?.data?.detail || '模板归档失败');
        } finally {
          setManaging(false);
        }
      }
    });
  };

  const run = async () => {
    if (!templateId || !question.trim()) return message.warning('请选择模板并填写本次分析问题');
    setLoading(true);
    try {
      const idempotencyKey = typeof globalThis.crypto?.randomUUID === 'function'
        ? globalThis.crypto.randomUUID()
        : `${templateId}-${Date.now()}`;
      const response = await axios.post(`${API_BASE}/api/analysis-templates/${templateId}/runs`, {
        session_id: String(sessionId), db_id: currentDb, question: question.trim(),
        parameters: { question: question.trim() }, idempotency_key: idempotencyKey
      });
      setOpen(false);
      await onRun?.(question.trim(), response.data.run_id);
    } catch (error) {
      message.error(error.response?.data?.detail || '模板运行创建失败');
    } finally {
      setLoading(false);
    }
  };

  return <>
    <Button size="small" icon={<BookOutlined />} disabled={disabled} onClick={() => setOpen(true)}>分析模板</Button>
    <Modal title="从分析模板开始" open={open} onCancel={() => !loading && setOpen(false)} onOk={run} okText="开始分析" confirmLoading={loading}>
      {!templates.length && !loading ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无可用模板，可先从成功结果保存模板草稿" /> : <>
        <Select
          style={{ width: '100%' }} placeholder="选择模板" value={templateId} onChange={setTemplateId}
          onSelect={selectTemplate}
          options={templates.map(item => ({
            value: item.id,
            label: <span>{item.name} <Tag color={item.status === 'published' ? 'green' : 'gold'}>{item.status === 'published' ? '已发布' : '草稿'}</Tag></span>
          }))}
        />
        {selectedTemplate && <div style={{ marginTop: 10, padding: '9px 10px', background: '#f8fafc', borderRadius: 8 }}>
          <div style={{ fontSize: 12, color: '#667085' }}>
            当前版本 v{selectedTemplate.current_version}
            {versions.map(version => <Tag key={version.id} color={version.is_current ? 'blue' : 'default'} style={{ marginLeft: 6 }}>
              v{version.version}{version.is_current ? '（当前）' : ''}
            </Tag>)}
          </div>
          <div style={{ marginTop: 6, fontSize: 12, color: '#667085' }}>
            已运行 {selectedTemplate.metrics?.run_count || 0} 次
            {selectedTemplate.metrics?.completion_rate != null
              ? ` · 完成率 ${(selectedTemplate.metrics.completion_rate * 100).toFixed(0)}%`
              : ' · 暂无效果数据'}
          </div>
          {(selectedTemplate.can_publish || selectedTemplate.can_manage) && <Space style={{ marginTop: 8 }}>
            {selectedTemplate.can_publish && selectedTemplate.status !== 'published' && <Button size="small" loading={managing} onClick={publish}>核验并发布</Button>}
            {selectedTemplate.can_manage && <Button size="small" danger disabled={managing} onClick={archive}>归档</Button>}
          </Space>}
        </div>}
        <Input.TextArea
          style={{ marginTop: 12 }} value={question} onChange={event => setQuestion(event.target.value)}
          autoSize={{ minRows: 3, maxRows: 6 }} placeholder="填写本次问题；模板会复用已验证的分析结构，并重新识别数据与条件"
        />
      </>}
    </Modal>
  </>;
}
