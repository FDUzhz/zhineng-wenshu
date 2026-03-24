import React, { useState, useRef, useEffect } from 'react';
import { Tabs, Table, Button, Space, Select, Input, message, Modal } from 'antd';
import { 
  CodeOutlined, TableOutlined, BarChartOutlined, 
  DownloadOutlined, PlayCircleOutlined, FileExcelOutlined,
  PushpinOutlined, FullscreenOutlined
} from '@ant-design/icons';
import ReactECharts from 'echarts-for-react';
import axios from 'axios';

export default function ResultPanel({
  sql: initialSql,
  data: initialData,
  chartType: initialChartType,
  onDataUpdate,
  onChartTypeChange,
  onPush,
  canViewSqlSource = true,
  currentUsername
}) {
  const [localSql, setLocalSql] = useState(initialSql);
  const [localData, setLocalData] = useState(initialData);
  const [localChartType, setLocalChartType] = useState(initialChartType || 'bar');
  const [isRunning, setIsRunning] = useState(false);
  
  const isTableOnly = localChartType === 'table' || localChartType === 'text_only';
  const [activeTab, setActiveTab] = useState(isTableOnly ? 'data' : 'chart');
  
  const chartRef = useRef(null);
  const [isEnlarged, setIsEnlarged] = useState(false);

  useEffect(() => {
    setLocalSql(initialSql);
    setLocalData(initialData);
    setLocalChartType(initialChartType || 'bar');
    setActiveTab((initialChartType === 'table' || initialChartType === 'text_only') ? 'data' : 'chart');
  }, [initialSql, initialData, initialChartType]);

  useEffect(() => {
    if (!canViewSqlSource && activeTab === 'sql') {
      setActiveTab('data');
    }
  }, [canViewSqlSource, activeTab]);

  const columns = localData && localData.length > 0 
    ? Object.keys(localData[0]).map(key => ({ title: key, dataIndex: key, key: key }))
    : [];

  // === 智能解析与清洗数据 ===
  const getEChartsOption = () => {
    if (!localData || localData.length === 0) return {};

    const keys = Object.keys(localData[0]);
    
    // 提取 X 轴 (优先找文本列，如果没有文本列就默认第一列)
    const xAxisKey = keys.find(k => typeof localData[0][k] === 'string' && isNaN(Number(localData[0][k]))) || keys[0];

    // 提取 Y 轴 (排除 X 轴，只取数值列，防止把 "类别" 这种纯文本拿去画高度导致白屏)
    let yAxisKeys = keys.filter(key => {
      if (key === xAxisKey) return false;
      const testVal = localData[0][key];
      return typeof testVal === 'number' || (typeof testVal === 'string' && !isNaN(parseFloat(testVal)));
    });

    // 如果没找到数值列，强行拿除了 xAxisKey 之外的列
    if (yAxisKeys.length === 0 && keys.length > 1) {
      yAxisKeys = [keys.find(k => k !== xAxisKey) || keys[1]];
    } else if (yAxisKeys.length === 0) {
      yAxisKeys = [keys[0]];
    }

    // 强制数据清洗，确保所有 Y 轴的数据都是 Number 类型
    const cleanData = localData.map(row => {
      const newRow = { ...row };
      yAxisKeys.forEach(k => {
        newRow[k] = parseFloat(newRow[k]) || 0;
      });
      return newRow;
    });

    // 准备 X 轴坐标数据
    const xData = cleanData.map(item => item[xAxisKey]);

    // 渲染饼图
    if (localChartType === 'pie') {
      return {
          tooltip: { trigger: 'item' },
          legend: { top: '5%', left: 'center', type: 'scroll' },
          // 显式隐藏 X 轴和 Y 轴，彻底消除幽灵坐标线
          xAxis: { show: false },
          yAxis: { show: false },
          series: [{ type: 'pie', radius: '50%', data: cleanData.map(item => ({ name: item[xAxisKey], value: item[yAxisKeys[0]] })) }]
        };
    }

    const isHorizontal = localChartType === 'horizontal_bar';
    const actualChartType = isHorizontal ? 'bar' : localChartType; // 条形图底层也是 bar

    // 构建所有数值列的 Series 数据
    const seriesData = yAxisKeys.map(key => ({
      name: key,
      type: actualChartType,
      data: cleanData.map(item => item[key]),
      label: { show: isHorizontal, position: 'right' } // 条形图默认在右侧显示数字，更直观
    }));

    // === 渲染条形图 ===
    if (isHorizontal) {
      return {
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        legend: { data: yAxisKeys },
        grid: { left: '3%', right: '8%', bottom: '3%', top: '15%', containLabel: true },
        xAxis: { type: 'value' },
        yAxis: { 
          type: 'category', 
          data: xData,
          axisLabel: { interval: 0, width: 100, overflow: 'truncate' } // 纵向刻度标签不需要旋转
        },
        series: seriesData
      };
    }

    // 渲染常规柱状图 / 折线图
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { data: yAxisKeys },
      grid: { bottom: '15%', containLabel: true },
      xAxis: { 
        type: 'category', 
        data: xData, 
        axisLabel: { 
          interval: 'auto',      
          rotate: 45,            
          overflow: 'truncate',  
          width: 80 
        } 
      },
      yAxis: { type: 'value' },
      series: seriesData
    };
  };

  const exportChart = () => {
    if (chartRef.current) {
      const base64 = chartRef.current.getEchartsInstance().getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#fff' });
      const link = document.createElement('a');
      link.href = base64;
      link.download = `chart_${Date.now()}.png`;
      link.click();
    }
  };

  const exportCSV = () => {
    if (!localData || localData.length === 0) return message.warning("没有可导出的数据");
    const keys = Object.keys(localData[0]);
    const csvContent = [
      keys.join(','),
      ...localData.map(row => keys.map(k => `"${row[k] !== null && row[k] !== undefined ? row[k] : ''}"`).join(','))
    ].join('\n');
    const blob = new Blob(['\uFEFF' + csvContent], { type: 'text/csv;charset=utf-8;' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = `data_export_${Date.now()}.csv`;
    link.click();
    message.success("CSV 导出成功！");
  };

  const handleRunSQL = async () => {
    if (!localSql.trim()) return message.warning("SQL 不能为空");
    setIsRunning(true);
    try {
      const res = await axios.post('http://localhost:8080/api/run_sql', {
        sql: localSql,
        username: currentUsername
      });
      message.success("执行成功！图表与数据已刷新。");
      if (onDataUpdate) {
        onDataUpdate(localSql, res.data.data, res.data.chart_suggestion);
      } else {
        setLocalData(res.data.data);
        const newChartSuggestion = res.data.chart_suggestion;
        setLocalChartType(newChartSuggestion === 'text_only' ? 'table' : newChartSuggestion);
        setActiveTab(newChartSuggestion === 'text_only' ? 'data' : 'chart');
      }
    } catch (error) {
      message.error(`执行失败: ${error.response?.data?.detail || error.message}`);
    } finally {
      setIsRunning(false);
    }
  };

  const handleTypeChange = (val) => {
    setLocalChartType(val);
    if (onChartTypeChange) {
      onChartTypeChange(val); 
    }
  };

  const items = [];
  if (!isTableOnly) {
    items.push({
      key: 'chart',
      label: <span><BarChartOutlined /> 图表分析</span>,
      children: (
        <div>
          <Space style={{ marginBottom: 16 }}>
            <span>切换图表:</span>
            <Select value={localChartType} onChange={handleTypeChange} style={{ width: 120 }}>
              <Select.Option value="bar">柱状图</Select.Option>
              <Select.Option value="horizontal_bar">条形图</Select.Option>
              <Select.Option value="line">折线图</Select.Option>
              <Select.Option value="pie">饼图</Select.Option>
            </Select>
            <Button icon={<FullscreenOutlined />} size="small" onClick={() => setIsEnlarged(true)}>全屏查看</Button>
            <Button icon={<DownloadOutlined />} size="small" onClick={exportChart}>导出图表</Button>
          </Space>
          <ReactECharts key={localChartType} ref={chartRef} option={getEChartsOption()} style={{ height: 350, width: '100%' }} />
        </div>
      ),
    });
  }

  items.push({
    key: 'data',
    label: <span><TableOutlined /> 数据明细</span>,
    children: (
      <div>
         <div style={{ textAlign: 'right', marginBottom: 10 }}>
           <Button icon={<FileExcelOutlined />} size="small" onClick={exportCSV}>导出 CSV</Button>
         </div>
         <Table dataSource={localData} columns={columns} size="small" pagination={{ pageSize: 5 }} rowKey={(record, index) => index} />
      </div>
    ),
  });

  if (canViewSqlSource) {
    items.push({
      key: 'sql',
      label: <span><CodeOutlined /> SQL 源码</span>,
      children: (
        <div style={{ background: '#282c34', padding: '16px', borderRadius: '8px' }}>
          <Input.TextArea value={localSql} onChange={(e) => setLocalSql(e.target.value)} autoSize={{ minRows: 3, maxRows: 15 }} style={{ fontFamily: 'monospace', background: 'transparent', color: '#abb2bf', border: 'none', boxShadow: 'none', padding: 0, fontSize: '14px' }} />
          <div style={{ textAlign: 'right', marginTop: '12px' }}>
            <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleRunSQL} loading={isRunning}>运行修改后的 SQL</Button>
          </div>
        </div>
      ),
    });
  }

  return (
    <>
      <Tabs 
        activeKey={activeTab} 
        onChange={setActiveTab} 
        items={items} 
        tabBarExtraContent={
          <Button type="primary" size="small" icon={<PushpinOutlined />} onClick={onPush} style={{ marginRight: 16 }}>
            添加到看板
          </Button>
        }
      />
      <Modal
        title="全屏数据查看"
        open={isEnlarged}
        footer={null}
        onCancel={() => setIsEnlarged(false)}
        width="80%"
        bodyStyle={{ height: '70vh', padding: '24px' }}
        destroyOnClose
      >
        <ReactECharts option={getEChartsOption()} style={{ height: '100%', width: '100%' }} notMerge={true} />
      </Modal>
    </>
  );
}