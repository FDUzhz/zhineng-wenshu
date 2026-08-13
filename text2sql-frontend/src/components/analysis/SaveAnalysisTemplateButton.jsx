import React, { useState } from 'react';
import { Button, Input, Modal, Select, message } from 'antd';
import { SaveOutlined } from '@ant-design/icons';
import axios from 'axios';
import API_BASE from '../../config';

export default function SaveAnalysisTemplateButton({ runId, defaultName, onSaved }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(defaultName || '可复用分析模板');
  const [scope, setScope] = useState('personal');
  const [saving, setSaving] = useState(false);
  if (!runId) return null;

  const save = async () => {
    if (!name.trim()) return message.warning('请输入模板名称');
    setSaving(true);
    try {
      const response = await axios.post(`${API_BASE}/api/analysis-runs/${runId}/templates`, {
        name: name.trim(), scope, description: '从已核验的问数结果创建'
      });
      message.success('已保存为模板草稿；租户模板需审核后发布');
      onSaved?.(response.data);
      setOpen(false);
    } catch (error) {
      message.error(error.response?.data?.detail || '模板保存失败，请稍后重试');
    } finally {
      setSaving(false);
    }
  };

  return <>
    <Button size="small" icon={<SaveOutlined />} onClick={() => setOpen(true)}>保存分析模板</Button>
    <Modal title="保存可复用分析模板" open={open} onCancel={() => !saving && setOpen(false)} onOk={save} confirmLoading={saving} okText="保存草稿">
      <div style={{ fontSize: 13, color: '#667085', marginBottom: 12 }}>
        模板只保存分析步骤和依赖，不保存结果数据、底层 SQL、敏感样本或本次筛选值。
      </div>
      <Input value={name} maxLength={300} onChange={event => setName(event.target.value)} placeholder="模板名称" />
      <Select
        style={{ width: '100%', marginTop: 10 }}
        value={scope}
        onChange={setScope}
        options={[
          { value: 'personal', label: '个人模板' },
          { value: 'tenant', label: '租户模板（需管理权限）' }
        ]}
      />
    </Modal>
  </>;
}
