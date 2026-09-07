/**
 * 平台管理员专属后台组件。
 *
 * 提供 SaaS 平台级别的租户生命周期管理功能：
 * - 查看所有入驻企业的统计数据（租户数、用户数）
 * - 新签企业入驻（创建隔离租户 + 超管账号）
 * - 编辑企业信息（名称、超管账号、密码重置）
 * - 停用/恢复企业租户（软删除机制，数据保留）
 *
 * 仅 platform_admin 角色可访问此组件。
 */
import React, { useState, useEffect, useRef } from 'react';
import { Layout, Typography, Card, Table, Button, Modal, Form, Input, message, Tag, Space, Statistic, Row, Col, Popconfirm, Tabs, Select, Divider } from 'antd';
import { CrownOutlined, PlusOutlined, LogoutOutlined, RocketOutlined, TeamOutlined, GlobalOutlined, EditOutlined, DeleteOutlined, ReloadOutlined, BookOutlined, UploadOutlined, DownloadOutlined } from '@ant-design/icons';
import axios from 'axios';
import API_BASE from '../config';

const { Header, Content } = Layout;
const { Title, Text } = Typography;

const TrainingContent = ({ text }) => (
  <pre style={{
    margin: 0,
    maxHeight: 220,
    overflow: 'auto',
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-word',
    background: '#f5f7fa',
    border: '1px solid #e5e7eb',
    borderRadius: 6,
    padding: 12,
    fontSize: 12,
  }}>
    {text || ''}
  </pre>
);

export default function PlatformAdmin({ currentUser, onLogout }) {
  const [tenants, setTenants] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isModalVisible, setIsModalVisible] = useState(false);
  const [isEditModalVisible, setIsEditModalVisible] = useState(false);
  const [editingTenant, setEditingTenant] = useState(null);
  const [trainingTenant, setTrainingTenant] = useState(null);
  const [trainingRecords, setTrainingRecords] = useState([]);
  const [trainingCounts, setTrainingCounts] = useState({ sql: 0, ddl: 0, documentation: 0, errors: 0 });
  const [isTrainingLoading, setIsTrainingLoading] = useState(false);
  const [platformSettings, setPlatformSettings] = useState({ saved_llms: [], default_llm_id: '' });
  const [platformRecords, setPlatformRecords] = useState([]);
  const [resourceModal, setResourceModal] = useState(null);
  const [editingResource, setEditingResource] = useState(null);
  const [bootstrapVisible, setBootstrapVisible] = useState(false);
  const [isImporting, setIsImporting] = useState(false);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();
  const [platformForm] = Form.useForm();
  const [resourceForm] = Form.useForm();
  const [bootstrapForm] = Form.useForm();
  const resourceImportRef = useRef(null);
  const llmImportRef = useRef(null);

  /**
   * 从后端拉取全平台租户列表及统计数据。
   *
   * 返回数据包含每个租户的 tenant_id、name、root_user、user_count、
   * llm_configured 状态、is_deleted 软删除标记等。
   */
  const fetchTenants = async () => {
    setIsLoading(true);
    try {
      const res = await axios.get(`${API_BASE}/api/platform/tenants`);
      setTenants(res.data.data);
    } catch {
      message.error("拉取大盘数据失败");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchTenants();
    fetchPlatformResources();
  }, []);

  const fetchPlatformResources = async () => {
    try {
      const resourcesRes = await axios.get(`${API_BASE}/api/platform/shared-resources`);
      const settings = resourcesRes.data?.settings || {};
      setPlatformSettings(settings);
      platformForm.setFieldsValue({
        saved_llms: settings.saved_llms || [],
        default_llm_id: settings.default_llm_id || '',
      });
      setPlatformRecords((resourcesRes.data?.data || []).filter(item => item.training_data_type === 'sql' || item.training_data_type === 'documentation'));
    } catch (error) {
      message.error(error.response?.data?.detail || '读取平台共享资源失败');
    }
  };

  const savePlatformSettings = async (values) => {
    try {
      await axios.post(`${API_BASE}/api/system_settings`, values);
      message.success('平台 AI 引擎池已保存，新建企业将自动继承');
      fetchPlatformResources();
    } catch (error) {
      message.error(error.response?.data?.detail || '保存平台 AI 引擎池失败');
    }
  };

  const openResourceModal = (type, record = null) => {
    setResourceModal(type);
    setEditingResource(record);
    resourceForm.resetFields();
    resourceForm.setFieldsValue(record ? (type === 'sql'
      ? { question: record.question, sql: record.content || record.sql }
      : { content: String(record.content || '').replace(/^\[GLOBAL\]\s*/i, '') }) : {});
  };

  const addPlatformResource = async (values) => {
    try {
      if (editingResource?.id) await axios.delete(`${API_BASE}/api/training/${editingResource.id}`);
      if (resourceModal === 'sql') {
        await axios.post(`${API_BASE}/api/training`, { question: values.question, sql: values.sql, scope: 'global' });
      } else {
        await axios.post(`${API_BASE}/api/train_doc`, { content: values.content, scope: 'global' });
      }
      message.success('平台共享知识已添加');
      setResourceModal(null);
      setEditingResource(null);
      fetchPlatformResources();
    } catch (error) {
      message.error(error.response?.data?.detail || '添加共享知识失败');
    }
  };

  const removePlatformResource = async (id) => {
    try {
      await axios.delete(`${API_BASE}/api/training/${id}`);
      message.success('共享知识已删除');
      fetchPlatformResources();
    } catch (error) {
      message.error(error.response?.data?.detail || '删除共享知识失败');
    }
  };

  const downloadText = (filename, content, type = 'text/plain;charset=utf-8') => {
    const blob = new Blob([content], { type });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
  };

  const csvEscape = value => `"${String(value ?? '').replace(/"/g, '""')}"`;
  const exportPlatformResources = (type) => {
    const rows = platformRecords.filter(item => item.training_data_type === type);
    if (!rows.length) return message.warning('当前没有可导出的平台资源');
    const header = type === 'sql' ? ['ID', '典型提问', '标准 SQL', '训练类型'] : ['ID', '生效范围', '规则内容', '训练类型'];
    const body = rows.map(item => type === 'sql'
      ? [item.id, item.question, item.content || item.sql, 'sql']
      : [item.id, '全局共享', String(item.content || '').replace(/^\[GLOBAL\]\s*/i, ''), 'documentation']);
    downloadText(type === 'sql' ? 'platform_sql_knowledge.csv' : 'platform_business_knowledge.csv', [header, ...body].map(row => row.map(csvEscape).join(',')).join('\n'), 'text/csv;charset=utf-8');
  };

  const parseCsv = text => {
    const rows = [];
    let row = [], field = '', quoted = false;
    for (let i = 0; i < text.length; i += 1) {
      const char = text[i];
      if (char === '"') {
        if (quoted && text[i + 1] === '"') { field += '"'; i += 1; } else quoted = !quoted;
      } else if (char === ',' && !quoted) { row.push(field); field = ''; }
      else if ((char === '\n' || char === '\r') && !quoted) {
        if (char === '\r' && text[i + 1] === '\n') i += 1;
        row.push(field); if (row.some(value => value.trim())) rows.push(row); row = []; field = '';
      } else field += char;
    }
    row.push(field); if (row.some(value => value.trim())) rows.push(row);
    if (rows.length < 2) return [];
    return rows.slice(1).map(values => rows[0].reduce((item, key, index) => ({ ...item, [key.trim()]: values[index] || '' }), {}));
  };

  const importPlatformCsv = async event => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setIsImporting(true);
    try {
      const rows = parseCsv(await file.text());
      const isSql = /典型提问|question/i.test(Object.keys(rows[0] || {}).join(','));
      let created = 0; let overwritten = 0;
      for (const row of rows) {
        const id = String(row.ID || row.id || '').trim();
        const existing = id && platformRecords.find(item => String(item.id) === id);
        if (existing) { await axios.delete(`${API_BASE}/api/training/${existing.id}`); overwritten += 1; }
        else created += 1;
        if (isSql) {
          const question = String(row['典型提问'] || row.question || '').trim();
          const sql = String(row['标准 SQL'] || row.sql || row.content || '').trim();
          if (question && sql) await axios.post(`${API_BASE}/api/training`, { question, sql, scope: 'global' });
        } else {
          const content = String(row['规则内容'] || row.content || '').trim();
          if (content) await axios.post(`${API_BASE}/api/train_doc`, { content, scope: 'global' });
        }
      }
      await fetchPlatformResources();
      message.success(`导入完成：新增 ${created} 条，覆盖 ${overwritten} 条`);
    } catch (error) {
      message.error(error.response?.data?.detail || error.message || '平台资源导入失败');
    } finally { setIsImporting(false); }
  };

  const exportLlmPool = () => downloadText('platform_llm_pool.json', JSON.stringify({ saved_llms: platformSettings.saved_llms || [], default_llm_id: platformSettings.default_llm_id || '' }, null, 2), 'application/json;charset=utf-8');
  const importLlmPool = async event => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const payload = JSON.parse(await file.text());
      const savedLlms = Array.isArray(payload) ? payload : payload.saved_llms;
      if (!Array.isArray(savedLlms)) throw new Error('JSON 必须包含 saved_llms 数组');
      const defaultId = payload.default_llm_id || savedLlms[0]?.id || '';
      await axios.post(`${API_BASE}/api/system_settings`, { saved_llms: savedLlms, default_llm_id: defaultId });
      message.success('AI 引擎池导入成功，平台共享配置已更新');
      fetchPlatformResources();
    } catch (error) { message.error(error.response?.data?.detail || error.message || 'AI 引擎池导入失败'); }
  };

  const bootstrapSharedResources = async values => {
    try {
      const res = await axios.post(`${API_BASE}/api/platform/shared-resources/bootstrap`, { source_tenant_id: values.source_tenant_id });
      message.success(`初始化完成：模型 ${res.data.llm_imported} 个，业务知识 ${res.data.documentation_imported} 条，SQL ${res.data.sql_imported} 条`);
      setBootstrapVisible(false);
      bootstrapForm.resetFields();
      fetchPlatformResources();
    } catch (error) { message.error(error.response?.data?.detail || '初始化平台共享资源失败'); }
  };

  /**
   * 创建新租户——同时开辟隔离数据孤岛并分配超管账号。
   *
   * 后端会执行：创建 Tenant 记录 + 创建 root_user + 初始化默认设置。
   */
  const handleCreateTenant = async (values) => {
    try {
      const res = await axios.post(`${API_BASE}/api/platform/create_tenant`, values);
      message.success(res.data.message);
      setIsModalVisible(false);
      form.resetFields();
      fetchTenants();
    } catch (error) {
      message.error(error.response?.data?.detail || "开通失败");
    }
  };

  /**
   * 打开编辑弹窗并预填当前租户信息。
   *
   * @param {Object} record - 租户数据行（含 tenant_id, name, root_user 等字段）
   */
  const handleOpenEdit = (record) => {
    setEditingTenant(record);
    editForm.setFieldsValue({
      name: record.name || '',
      root_username: record.root_user || '',
      root_password: ''
    });
    setIsEditModalVisible(true);
  };

  /**
   * 提交租户信息更新。
   *
   * 密码字段留空表示保持原密码不变，仅当用户输入新密码时才传递。
   */
  const handleUpdateTenant = async (values) => {
    if (!editingTenant) return;
    try {
      const payload = {
        name: values.name,
        root_username: values.root_username,
      };
      if (values.root_password && values.root_password.trim()) {
        payload.root_password = values.root_password;
      }

      const res = await axios.put(`${API_BASE}/api/platform/tenants/${editingTenant.tenant_id}`, payload);
      message.success(res.data.message || '企业信息更新成功');
      setIsEditModalVisible(false);
      setEditingTenant(null);
      editForm.resetFields();
      fetchTenants();
    } catch (error) {
      message.error(error.response?.data?.detail || '更新失败');
    }
  };

  /**
   * 停用企业租户（软删除）。
   *
   * 停用后该企业所有用户无法登录，但数据完整保留。可通过恢复操作重新激活。
   */
  const handleDeleteTenant = async (tenantId) => {
    try {
      const res = await axios.delete(`${API_BASE}/api/platform/tenants/${tenantId}`);
      message.success(res.data.message || '企业已停用');
      fetchTenants();
    } catch (error) {
      message.error(error.response?.data?.detail || '停用失败');
    }
  };

  /**
   * 恢复已停用的企业租户。
   *
   * 清除软删除标记，该企业所有用户恢复登录能力。
   */
  const handleRestoreTenant = async (tenantId) => {
    try {
      const res = await axios.post(`${API_BASE}/api/platform/tenants/${tenantId}/restore`);
      message.success(res.data.message || '企业已恢复');
      fetchTenants();
    } catch (error) {
      message.error(error.response?.data?.detail || '恢复失败');
    }
  };

  const handleOpenTrainingSnapshot = async (record) => {
    setTrainingTenant(record);
    setTrainingRecords([]);
    setTrainingCounts({ sql: 0, ddl: 0, documentation: 0, errors: 0 });
    setIsTrainingLoading(true);
    try {
      const res = await axios.get(`${API_BASE}/api/platform/tenants/${record.tenant_id}/training?include_schema=true`);
      setTrainingRecords(res.data.data || []);
      setTrainingCounts(res.data.counts || { sql: 0, ddl: 0, documentation: 0, errors: 0 });
      if (res.data.source_status === 'unavailable') {
        message.warning('当前数据源无法按问答路径恢复，已仅展示可读取的业务知识');
      }
    } catch (error) {
      message.error(error.response?.data?.detail || '读取训练记忆失败');
    } finally {
      setIsTrainingLoading(false);
    }
  };

  const sqlTrainingRecords = trainingRecords.filter(item => item.training_data_type === 'sql' || item.question);
  const ddlTrainingRecords = trainingRecords.filter(item => item.training_data_type === 'ddl' || String(item.content || '').trim().toUpperCase().startsWith('CREATE '));
  const docTrainingRecords = trainingRecords.filter(item => item.training_data_type === 'documentation' && !String(item.content || '').trim().toUpperCase().startsWith('CREATE '));

  return (
    <Layout style={{ minHeight: '100vh', background: '#f0f2f5' }}>
      <Header style={{ background: '#001529', padding: '0 24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <CrownOutlined style={{ fontSize: '24px', color: '#faad14' }} />
          <Title level={4} style={{ color: '#fff', margin: 0, letterSpacing: '1px' }}>SaaS 平台运营总控室</Title>
        </div>
        <Space size="large">
          <span style={{ color: '#fff' }}>欢迎，平台管理员 ({currentUser.username})</span>
          <Button type="primary" danger icon={<LogoutOutlined />} onClick={onLogout}>安全退出</Button>
        </Space>
      </Header>

      <Content style={{ padding: '24px 48px' }}>
        <Row gutter={24} style={{ marginBottom: 24 }}>
          <Col span={8}>
            <Card bordered={false} style={{ borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}>
              <Statistic title="已入驻企业 (Tenants)" value={tenants.filter(t => !t.is_deleted).length} prefix={<GlobalOutlined style={{ color: '#1677ff' }} />} />
            </Card>
          </Col>
          <Col span={8}>
            <Card bordered={false} style={{ borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}>
              <Statistic title="平台总用户数" value={tenants.reduce((acc, curr) => acc + curr.user_count, 0)} prefix={<TeamOutlined style={{ color: '#52c41a' }} />} />
            </Card>
          </Col>
        </Row>

        <Card title="平台共享资源中心" extra={<Button icon={<ReloadOutlined />} onClick={() => setBootstrapVisible(true)}>从已有企业初始化</Button>} bordered={false} style={{ marginBottom: 24, borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}>
          <Text type="secondary">这里维护的 AI 引擎、标准 SQL 样例和全局业务知识会被所有企业直接使用，企业无需重复配置。</Text>
          <Divider />
          <Row gutter={16}>
            <Col xs={24} lg={8}>
              <Card size="small" title="AI 引擎池" extra={<Space size={4}><input ref={llmImportRef} type="file" accept=".json,application/json" style={{ display: 'none' }} onChange={importLlmPool} /><Button type="link" icon={<UploadOutlined />} onClick={() => llmImportRef.current?.click()}>导入</Button><Button type="link" icon={<DownloadOutlined />} onClick={exportLlmPool}>导出</Button><Button type="link" onClick={() => platformForm.submit()}>保存</Button></Space>}>
                <Form form={platformForm} layout="vertical" onFinish={savePlatformSettings}>
                  <Form.List name="saved_llms">
                    {(fields, { add, remove }) => <>
                      {fields.map(({ key, name, ...restField }) => <Space key={key} align="start" style={{ display: 'flex', marginBottom: 8 }}>
                        <Form.Item {...restField} name={[name, 'id']} rules={[{ required: true }]}><Input placeholder="ID" /></Form.Item>
                        <Form.Item {...restField} name={[name, 'model']} rules={[{ required: true }]}><Input placeholder="模型" /></Form.Item>
                        <Form.Item {...restField} name={[name, 'base_url']} rules={[{ required: true }]}><Input placeholder="Base URL" /></Form.Item>
                        <Form.Item {...restField} name={[name, 'api_key']} rules={[{ required: true }]}><Input.Password placeholder="API Key" /></Form.Item>
                        <Button danger type="link" onClick={() => remove(name)}>删除</Button>
                      </Space>)}
                      <Button type="dashed" block onClick={() => add({ id: `llm_${Date.now()}` })}>添加模型</Button>
                    </>}
                  </Form.List>
                  <Form.Item label="默认模型" name="default_llm_id" style={{ marginTop: 12 }}>
                    <Select options={(platformSettings.saved_llms || []).map(item => ({ label: `${item.id} · ${item.model}`, value: item.id }))} placeholder="选择默认模型" />
                  </Form.Item>
                </Form>
              </Card>
            </Col>
            <Col xs={24} lg={8}>
              <Card size="small" title="全局 SQL 样例" extra={<Space size={4}><Button type="link" icon={<UploadOutlined />} loading={isImporting} onClick={() => resourceImportRef.current?.click()}>导入</Button><Button type="link" icon={<DownloadOutlined />} onClick={() => exportPlatformResources('sql')}>导出</Button><Button type="link" onClick={() => openResourceModal('sql')}>新增</Button></Space>}>
                <Table size="small" pagination={{ pageSize: 10 }} dataSource={platformRecords.filter(item => item.training_data_type === 'sql')} rowKey="id" columns={[{ title: '问题', dataIndex: 'question', ellipsis: true }, { title: '操作', render: (_, r) => <Space><Button type="link" onClick={() => openResourceModal('sql', r)}>编辑</Button><Popconfirm title="删除这条平台样例？" onConfirm={() => removePlatformResource(r.id)}><Button danger type="link">删除</Button></Popconfirm></Space> }]} />
              </Card>
            </Col>
            <Col xs={24} lg={8}>
              <Card size="small" title="全局业务知识 / 术语" extra={<Space size={4}><Button type="link" icon={<UploadOutlined />} loading={isImporting} onClick={() => resourceImportRef.current?.click()}>导入</Button><Button type="link" icon={<DownloadOutlined />} onClick={() => exportPlatformResources('documentation')}>导出</Button><Button type="link" onClick={() => openResourceModal('doc')}>新增</Button></Space>}>
                <Table size="small" pagination={{ pageSize: 10 }} dataSource={platformRecords.filter(item => item.training_data_type === 'documentation')} rowKey="id" columns={[{ title: '内容', dataIndex: 'content', ellipsis: true }, { title: '操作', render: (_, r) => <Space><Button type="link" onClick={() => openResourceModal('doc', r)}>编辑</Button><Popconfirm title="删除这条平台知识？" onConfirm={() => removePlatformResource(r.id)}><Button danger type="link">删除</Button></Popconfirm></Space> }]} />
              </Card>
            </Col>
          </Row>
          <input ref={resourceImportRef} type="file" accept=".csv,text/csv" style={{ display: 'none' }} onChange={importPlatformCsv} />
          <Text type="secondary" style={{ display: 'block', marginTop: 12 }}>知识库 CSV 支持字段：SQL 使用“典型提问、标准 SQL、ID”；业务知识使用“规则内容、ID”。带有现有 ID 的记录会覆盖原记录。</Text>
        </Card>

        <Card
          title="企业客户大盘 (Tenants Management)"
          bordered={false}
          style={{ borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}
          extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setIsModalVisible(true)} style={{ background: '#faad14', borderColor: '#faad14', color: '#000', fontWeight: 'bold' }}>新签企业入驻</Button>}
        >
          <Table
            dataSource={tenants}
            rowKey="tenant_id"
            loading={isLoading}
            pagination={{ pageSize: 10 }}
            columns={[
              { title: '企业隔离标识 (Tenant ID)', dataIndex: 'tenant_id', render: t => <strong style={{ fontFamily: 'monospace', color: '#1677ff' }}>{t}</strong> },
              { title: '企业名称', dataIndex: 'name', render: t => t || <span style={{ color: '#999' }}>未设置</span> },
              { title: '企业超管账号', dataIndex: 'root_user', render: t => <Tag color="red">{t}</Tag> },
              { title: '员工规模', dataIndex: 'user_count', render: c => <span>{c} 人</span> },
              { title: 'AI 引擎状态', dataIndex: 'llm_configured', render: isReady => isReady ? <Tag color="success">已配置</Tag> : <Tag color="warning">未配置</Tag> },
              { title: '租户状态', dataIndex: 'is_deleted', render: (v, r) => v ? <Tag color="error">已停用{r.deleted_at ? ` (${r.deleted_at.slice(0, 19).replace('T', ' ')})` : ''}</Tag> : <Tag color="success">正常</Tag> },
              {
                title: '操作',
                key: 'actions',
                render: (_, record) => (
                  <Space>
                    <Button size="small" icon={<BookOutlined />} onClick={() => handleOpenTrainingSnapshot(record)} disabled={record.is_deleted}>
                      知识
                    </Button>
                    <Button size="small" icon={<EditOutlined />} onClick={() => handleOpenEdit(record)} disabled={record.is_deleted}>
                      编辑
                    </Button>
                    {record.is_deleted ? (
                      <Button size="small" type="primary" icon={<ReloadOutlined />} onClick={() => handleRestoreTenant(record.tenant_id)}>
                        恢复
                      </Button>
                    ) : (
                      <Popconfirm
                        title="确认停用该企业？"
                        description={`停用后该企业将无法登录，但数据会保留：${record.tenant_id}`}
                        okText="确认停用"
                        cancelText="取消"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => handleDeleteTenant(record.tenant_id)}
                      >
                        <Button size="small" danger icon={<DeleteOutlined />}>
                          停用
                        </Button>
                      </Popconfirm>
                    )}
                  </Space>
                )
              },
            ]}
          />
        </Card>
      </Content>

      <Modal title={editingResource ? '编辑平台共享知识' : (resourceModal === 'sql' ? '新增全局 SQL 样例' : '新增全局业务知识')} open={!!resourceModal} onCancel={() => { setResourceModal(null); setEditingResource(null); }} footer={null} destroyOnClose>
        <Form form={resourceForm} layout="vertical" onFinish={addPlatformResource}>
          {resourceModal === 'sql' ? <><Form.Item label="典型提问" name="question" rules={[{ required: true }]}><Input.TextArea rows={3} /></Form.Item><Form.Item label="标准 SQL" name="sql" rules={[{ required: true }]}><Input.TextArea rows={6} /></Form.Item></> : <Form.Item label="知识内容或术语定义" name="content" rules={[{ required: true }]}><Input.TextArea rows={8} /></Form.Item>}
          <Button type="primary" htmlType="submit" block>保存到平台共享库</Button>
        </Form>
      </Modal>

      <Modal title="从已有企业初始化平台共享资源" open={bootstrapVisible} onCancel={() => setBootstrapVisible(false)} footer={null} destroyOnClose>
        <div style={{ marginBottom: 16, color: '#8c6d1f', background: '#fffbe6', border: '1px solid #ffe58f', borderRadius: 6, padding: 12 }}>
          将复制该企业已有的 AI 引擎池、带有 [GLOBAL] 标记的业务知识和 SQL 样例到平台共享库。已有平台资源不会被删除；重复执行可能产生重复样例。
        </div>
        <Form form={bootstrapForm} layout="vertical" onFinish={bootstrapSharedResources}>
          <Form.Item label="选择迁移源企业" name="source_tenant_id" rules={[{ required: true, message: '请选择企业' }]}>
            <Select options={tenants.filter(item => !item.is_deleted).map(item => ({ label: `${item.name || item.tenant_id} (${item.tenant_id})`, value: item.tenant_id }))} placeholder="请选择已有企业" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block>确认初始化平台资源</Button>
        </Form>
      </Modal>

      <Modal title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><RocketOutlined style={{ color: '#faad14' }} /> 一键开通新企业租户</div>} open={isModalVisible} onCancel={() => setIsModalVisible(false)} footer={null}>
        <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#fffbe6', padding: '12px', borderRadius: '8px', border: '1px solid #ffe58f' }}>
          提示：提交后，系统将在底层立即开辟一块物理隔离的数据孤岛。
        </div>
        <Form form={form} layout="vertical" onFinish={handleCreateTenant}>
          <Form.Item label="新企业唯一标识" name="new_tenant_id" rules={[{ required: true }]}><Input size="large" /></Form.Item>
          <Form.Item label="交付给客户的超管账号 (如 admin)" name="root_username" rules={[{ required: true }]}><Input size="large" /></Form.Item>
          <Form.Item label="初始密码" name="root_password" rules={[{ required: true }]}><Input.Password size="large" /></Form.Item>
          <Button type="primary" htmlType="submit" block size="large" style={{ background: '#faad14', borderColor: '#faad14', color: '#000', fontWeight: 'bold' }}>开通新企业</Button>
        </Form>
      </Modal>

      <Modal
        title={`编辑企业客户：${editingTenant?.tenant_id || ''}`}
        open={isEditModalVisible}
        onCancel={() => {
          setIsEditModalVisible(false);
          setEditingTenant(null);
          editForm.resetFields();
        }}
        footer={null}
      >
        <Form form={editForm} layout="vertical" onFinish={handleUpdateTenant}>
          <Form.Item label="企业名称" name="name">
            <Input size="large" placeholder="选填" />
          </Form.Item>
          <Form.Item label="企业超管账号" name="root_username" rules={[{ required: true, message: '请输入超管账号' }]}>
            <Input size="large" />
          </Form.Item>
          <Form.Item label="重置超管密码（留空则不修改）" name="root_password">
            <Input.Password size="large" placeholder="留空表示保持原密码" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block size="large">保存修改</Button>
        </Form>
      </Modal>

      <Modal
        title={`训练记忆：${trainingTenant?.tenant_id || ''}`}
        open={!!trainingTenant}
        onCancel={() => setTrainingTenant(null)}
        footer={<Button onClick={() => setTrainingTenant(null)}>关闭</Button>}
        width={1000}
        destroyOnClose
      >
        <Row gutter={16} style={{ marginBottom: 16 }}>
          <Col span={6}><Statistic title="业务知识" value={trainingCounts.documentation || 0} /></Col>
          <Col span={6}><Statistic title="SQL 经验" value={trainingCounts.sql || 0} /></Col>
          <Col span={6}><Statistic title="表结构 DDL" value={trainingCounts.ddl || 0} /></Col>
          <Col span={6}><Statistic title="异常记录" value={trainingCounts.errors || 0} valueStyle={{ color: trainingCounts.errors ? '#cf1322' : undefined }} /></Col>
        </Row>
        <Tabs defaultActiveKey="ddl">
          <Tabs.TabPane tab="表结构 DDL" key="ddl">
            <Table
              dataSource={ddlTrainingRecords}
              rowKey={(record, index) => record.id || `ddl_${index}`}
              loading={isTrainingLoading}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              size="small"
              columns={[
                { title: '类型', dataIndex: 'object_type', width: '10%', render: value => value === 'view' ? <Tag color="purple">视图</Tag> : <Tag color="geekblue">表</Tag> },
                { title: '名称', dataIndex: 'object_name', width: '18%', render: value => <Text code>{value || '-'}</Text> },
                { title: '记录 ID', dataIndex: 'id', width: '20%', render: value => <Text code>{value || '-'}</Text> },
                { title: '内容', dataIndex: 'content', render: value => <TrainingContent text={value} /> },
              ]}
            />
          </Tabs.TabPane>
          <Tabs.TabPane tab="SQL 经验" key="sql">
            <Table
              dataSource={sqlTrainingRecords}
              rowKey={(record, index) => record.id || `sql_${index}`}
              loading={isTrainingLoading}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              size="small"
              columns={[
                { title: '记录 ID', dataIndex: 'id', width: '20%', render: value => <Text code>{value || '-'}</Text> },
                { title: '典型提问', dataIndex: 'question', width: '24%', render: value => value || '-' },
                { title: 'SQL', dataIndex: 'content', render: value => <TrainingContent text={value} /> },
              ]}
            />
          </Tabs.TabPane>
          <Tabs.TabPane tab="业务知识" key="documentation">
            <Table
              dataSource={docTrainingRecords}
              rowKey={(record, index) => record.id || `doc_${index}`}
              loading={isTrainingLoading}
              pagination={{ pageSize: 10, showSizeChanger: false }}
              size="small"
              columns={[
                { title: '记录 ID', dataIndex: 'id', width: '22%', render: value => <Text code>{value || '-'}</Text> },
                { title: '内容', dataIndex: 'content', render: value => <TrainingContent text={value} /> },
              ]}
            />
          </Tabs.TabPane>
        </Tabs>
      </Modal>
    </Layout>
  );
}
