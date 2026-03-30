import React, { useState, useEffect } from 'react';
import { Layout, Typography, Card, Table, Button, Modal, Form, Input, message, Tag, Space, Statistic, Row, Col } from 'antd';
import { CrownOutlined, PlusOutlined, LogoutOutlined, RocketOutlined, TeamOutlined, GlobalOutlined } from '@ant-design/icons';
import axios from 'axios';
import API_BASE from '../config';

const { Header, Content } = Layout;
const { Title } = Typography;

export default function PlatformAdmin({ currentUser, onLogout }) {
  const [tenants, setTenants] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isModalVisible, setIsModalVisible] = useState(false);
  const [form] = Form.useForm();

  const fetchTenants = async () => {
    setIsLoading(true);
    try {
      const res = await axios.get(`${API_BASE}/api/platform/tenants`);
      setTenants(res.data.data);
    } catch (error) {
      message.error("拉取大盘数据失败");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    fetchTenants();
  }, []);

  const handleCreateTenant = async (values) => {
    try {
      const res = await axios.post(`${API_BASE}/api/platform/create_tenant`, values);
      message.success(res.data.message);
      setIsModalVisible(false);
      form.resetFields();
      fetchTenants(); // 刷新大盘
    } catch (error) {
      message.error(error.response?.data?.detail || "开通失败");
    }
  };

  return (
    <Layout style={{ minHeight: '100vh', background: '#f0f2f5' }}>
      <Header style={{ background: '#001529', padding: '0 24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <CrownOutlined style={{ fontSize: '24px', color: '#faad14' }} />
          <Title level={4} style={{ color: '#fff', margin: 0, letterSpacing: '1px' }}>SaaS 平台运营总控室</Title>
        </div>
        <Space size="large">
          <span style={{ color: '#fff' }}>欢迎，上帝权限 ({currentUser.username})</span>
          <Button type="primary" danger icon={<LogoutOutlined />} onClick={onLogout}>安全退出</Button>
        </Space>
      </Header>

      <Content style={{ padding: '24px 48px' }}>
        <Row gutter={24} style={{ marginBottom: 24 }}>
          <Col span={8}>
            <Card bordered={false} style={{ borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}>
              <Statistic title="已入驻企业 (Tenants)" value={tenants.length} prefix={<GlobalOutlined style={{ color: '#1677ff' }} />} />
            </Card>
          </Col>
          <Col span={8}>
            <Card bordered={false} style={{ borderRadius: 12, boxShadow: '0 2px 8px rgba(0,0,0,0.05)' }}>
              <Statistic title="平台总用户数" value={tenants.reduce((acc, curr) => acc + curr.user_count, 0)} prefix={<TeamOutlined style={{ color: '#52c41a' }} />} />
            </Card>
          </Col>
        </Row>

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
              { title: '企业超管账号', dataIndex: 'root_user', render: t => <Tag color="red">{t}</Tag> },
              { title: '员工规模', dataIndex: 'user_count', render: c => <span>{c} 人</span> },
              { title: 'AI 引擎状态', dataIndex: 'llm_configured', render: isReady => isReady ? <Tag color="success">已配置</Tag> : <Tag color="warning">未配置</Tag> },
            ]}
          />
        </Card>
      </Content>

      <Modal title={<div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}><RocketOutlined style={{ color: '#faad14' }} /> 一键开通新企业租户</div>} open={isModalVisible} onCancel={() => setIsModalVisible(false)} footer={null}>
        <div style={{ marginBottom: 16, color: '#666', fontSize: 13, backgroundColor: '#fffbe6', padding: '12px', borderRadius: '8px', border: '1px solid #ffe58f' }}>
          提示：提交后，系统将在底层立即开辟一块物理隔离的数据孤岛。
        </div>
        <Form form={form} layout="vertical" onFinish={handleCreateTenant}>
          <Form.Item label="新企业唯一标识 (建议用英文，如 tenant_bytedance)" name="new_tenant_id" rules={[{ required: true }]}><Input size="large" /></Form.Item>
          <Form.Item label="交付给客户的超管账号 (如 admin_bytedance)" name="root_username" rules={[{ required: true }]}><Input size="large" /></Form.Item>
          <Form.Item label="初始密码" name="root_password" rules={[{ required: true }]}><Input.Password size="large" /></Form.Item>
          <Button type="primary" htmlType="submit" block size="large" style={{ background: '#faad14', borderColor: '#faad14', color: '#000', fontWeight: 'bold' }}>开通新企业</Button>
        </Form>
      </Modal>
    </Layout>
  );
}