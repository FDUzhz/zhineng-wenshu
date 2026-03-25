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
  canViewSql,
  canEditSql,
  onDataUpdate, 
  onChartTypeChange, 
  onPush, 
  msgId
}) {
  const [localSql, setLocalSql] = useState(initialSql);
  const [localData, setLocalData] = useState(initialData);
  const [localChartType, setLocalChartType] = useState(initialChartType || 'bar');
  const [isRunning, setIsRunning] = useState(false);
  
  const isTableOnly = localChartType === 'table' || localChartType === 'text_only';
  const [activeTab, setActiveTab] = useState(isTableOnly ? 'data' : 'chart');
  
  const chartRef = useRef(null);
  const enlargedChartRef = useRef(null);
  const [isEnlarged, setIsEnlarged] = useState(false);

  // 极核引擎：生成当前组件实例的唯一 ID，防止事件总线引起无限死循环
  const instanceId = useRef(Math.random().toString(36).substring(2, 9)).current;

  useEffect(() => {
    setLocalSql(initialSql);
    setLocalData(initialData);
    setLocalChartType(initialChartType || 'bar');
    setActiveTab((initialChartType === 'table' || initialChartType === 'text_only') ? 'data' : 'chart');
  }, [initialSql, initialData, initialChartType]);

  const columns = localData && localData.length > 0 
    ? Object.keys(localData[0]).map(key => ({ title: key, dataIndex: key, key: key }))
    : [];

  // ==========================================
  // 全局滚动记忆：广播中心与恢复中心
  // ==========================================
  const handleDataZoom = (params) => {
    let start = params.batch ? params.batch[0].start : params.start;
    let end = params.batch ? params.batch[0].end : params.end;
    if (start !== undefined && end !== undefined && msgId) {
       const cacheKey = `msg_${msgId}`;
       if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};
       const currentCache = window.__CHART_ZOOM_CACHE__[cacheKey];
       
       // 仅在滚动数值真发生变化时才广播，阻断无限死循环
       if (!currentCache || currentCache.start !== start || currentCache.end !== end) {
           window.__CHART_ZOOM_CACHE__[cacheKey] = { start, end };
           // 抛出自定义事件：让看板里所有监听同一个 cacheKey 的图表动起来
           window.dispatchEvent(new CustomEvent('echarts-sync-zoom', {
             detail: { cacheKey, start, end, senderId: instanceId }
           }));
       }
    }
  };
  const onEvents = { datazoom: handleDataZoom };

  // 监听来自看板的同步广播
  useEffect(() => {
    const onSyncZoom = (e) => {
      const { cacheKey, start, end, senderId } = e.detail;
      // 如果收到的广播属于我这个消息 ID，且发送者不是我自己
      if (cacheKey === `msg_${msgId}` && senderId !== instanceId) {
        const chart = chartRef.current?.getEchartsInstance();
        if (chart) chart.dispatchAction({ type: 'dataZoom', start, end });
        
        const enlargedChart = enlargedChartRef.current?.getEchartsInstance();
        if (enlargedChart) enlargedChart.dispatchAction({ type: 'dataZoom', start, end });
      }
    };
    window.addEventListener('echarts-sync-zoom', onSyncZoom);
    return () => window.removeEventListener('echarts-sync-zoom', onSyncZoom);
  }, [msgId, instanceId]);

  // 组件挂载/切回页面时，瞬间恢复到之前的滚动位置
  useEffect(() => {
    if (msgId && activeTab === 'chart') {
       const cache = window.__CHART_ZOOM_CACHE__?.[`msg_${msgId}`];
       if (cache) {
         // 给 ECharts 50ms 的实例化时间，然后强行执行滚动动作
         setTimeout(() => {
           chartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
           enlargedChartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
         }, 50);
       }
    }
  }, [msgId, localChartType, localData, activeTab, isEnlarged]);

  const getEChartsOption = () => {
    if (!localData || localData.length === 0) return {};

    const keys = Object.keys(localData[0]);
    const xAxisKey = keys.find(k => typeof localData[0][k] === 'string' && isNaN(Number(localData[0][k]))) || keys[0];

    let yAxisKeys = keys.filter(key => {
      if (key === xAxisKey) return false;
      const testVal = localData[0][key];
      return typeof testVal === 'number' || (typeof testVal === 'string' && !isNaN(parseFloat(testVal)));
    });

    if (yAxisKeys.length === 0 && keys.length > 1) yAxisKeys = [keys.find(k => k !== xAxisKey) || keys[1]];
    else if (yAxisKeys.length === 0) yAxisKeys = [keys[0]];

    const cleanData = localData.map(row => {
      const newRow = { ...row };
      yAxisKeys.forEach(k => { newRow[k] = parseFloat(newRow[k]) || 0; });
      return newRow;
    });

    const xData = cleanData.map(item => item[xAxisKey]);

    const dataThreshold = 12; 
    const showDataZoom = cleanData.length > dataThreshold;
    const zoomEndPercent = Math.max(1, Math.floor((dataThreshold / cleanData.length) * 100));

    const cache = window.__CHART_ZOOM_CACHE__?.[`msg_${msgId}`];
    const initialStart = cache ? cache.start : 0;
    const initialEnd = cache ? cache.end : zoomEndPercent;

    const isHorizontal = localChartType === 'horizontal_bar';
    const actualChartType = isHorizontal ? 'bar' : localChartType;

    const seriesData = yAxisKeys.map(key => ({
      name: key,
      type: actualChartType,
      data: cleanData.map(item => item[key]),
      label: { show: isHorizontal, position: 'right' } 
    }));

    if (localChartType === 'pie') {
      return {
          tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
          legend: { top: 0, left: 'center', type: 'scroll', width: '90%' },
          series: [{ 
            type: 'pie', 
            radius: '45%', 
            center: ['50%', '55%'], 
            labelLayout: { hideOverlap: true },
            labelLine: { length: 10, length2: 10 },
            data: cleanData.map(item => ({ name: item[xAxisKey], value: item[yAxisKeys[0]] })) 
          }]
        };
    }

    if (isHorizontal) {
      return {
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        legend: { data: yAxisKeys, top: 0, type: 'scroll' },
        // 统一向内收紧 8%，防止左边文字和右侧滚动条越界
        grid: { left: '8%', right: showDataZoom ? 55 : 20, bottom: '8%', top: 40, containLabel: true },
        xAxis: { type: 'value' },
        yAxis: { 
          type: 'category', 
          data: xData,
          axisLabel: { interval: 0, rotate: 45, width: 100, overflow: 'truncate', hideOverlap: true },
          inverse: true
        },
        dataZoom: showDataZoom ? [
          { type: 'slider', yAxisIndex: 0, right: 15, width: 24, start: initialStart, end: initialEnd, brushSelect: false }
        ] : [],
        series: seriesData
      };
    }

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { data: yAxisKeys, top: 0, type: 'scroll' },
      // 统一向内收紧 8%
      grid: { left: '8%', right: 20, bottom: showDataZoom ? 60 : 30, top: 40, containLabel: true },
      xAxis: { 
        type: 'category', 
        data: xData, 
        axisLabel: { interval: 'auto', rotate: 45, overflow: 'truncate', width: 80, hideOverlap: true } 
      },
      yAxis: { type: 'value' },
      dataZoom: showDataZoom ? [
        { type: 'slider', xAxisIndex: 0, bottom: 10, height: 24, left: '8%', right: '8%', start: initialStart, end: initialEnd, brushSelect: false }
      ] : [],
      series: seriesData
    };
  };

  // 高清单图导出
  const exportChart = () => {
    if (chartRef.current) {
      const base64 = chartRef.current.getEchartsInstance().getDataURL({ 
        type: 'png', 
        pixelRatio: 4,  // 设置极高像素比
        backgroundColor: '#fff' 
      });
      const link = document.createElement('a');
      link.href = base64; 
      link.download = `分析图表_${Date.now()}.png`; 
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
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = `data_export_${Date.now()}.csv`; link.click();
    message.success("CSV 导出成功！");
  };

  const handleRunSQL = async () => {
    if (!localSql.trim()) return message.warning("SQL 不能为空");
    setIsRunning(true);
    try {
      const res = await axios.post('http://localhost:8080/api/run_sql', {sql: localSql});
      message.success("执行成功！图表与数据已刷新。");
      if (onDataUpdate) onDataUpdate(localSql, res.data.data, res.data.chart_suggestion);
      else {
        setLocalData(res.data.data);
        const newChartSuggestion = res.data.chart_suggestion;
        setLocalChartType(newChartSuggestion === 'text_only' ? 'table' : newChartSuggestion);
        setActiveTab(newChartSuggestion === 'text_only' ? 'data' : 'chart');
      }
    } catch (error) { message.error(`执行失败: ${error.response?.data?.detail || error.message}`); } 
    finally { setIsRunning(false); }
  };

  const handleTypeChange = (val) => {
    setLocalChartType(val);
    if (onChartTypeChange) onChartTypeChange(val); 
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
          <ReactECharts key={localChartType} ref={chartRef} option={getEChartsOption()} onEvents={onEvents} style={{ height: 350, width: '100%' }} notMerge={true} lazyUpdate={true} />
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
         <Table 
           dataSource={localData} 
           columns={columns} 
           size="small" 
           pagination={{ 
             defaultPageSize: 5, 
             showSizeChanger: true, 
             pageSizeOptions: ['5', '10', '20', '50'] 
           }}
           rowKey={(record, index) => index} />
      </div>
    ),
  });

  if (canViewSql) {
    items.push({
      key: 'sql',
      label: <span><CodeOutlined /> SQL 源码</span>,
      children: (
        <div style={{ background: '#282c34', padding: '16px', borderRadius: '8px' }}>
          {canEditSql ? (
            <Input.TextArea value={localSql} onChange={(e) => setLocalSql(e.target.value)} autoSize={{ minRows: 3, maxRows: 15 }} style={{ fontFamily: 'monospace', background: 'transparent', color: '#abb2bf', border: 'none', boxShadow: 'none', padding: 0, fontSize: '14px' }} />
          ) : (
            <div style={{ fontFamily: 'monospace', color: '#abb2bf', fontSize: '14px', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{localSql}</div>
          )}
          {canEditSql && (
            <div style={{ textAlign: 'right', marginTop: '12px' }}>
              <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleRunSQL} loading={isRunning}>运行修改后的 SQL</Button>
            </div>
          )}
        </div>
      ),
    });
  }

  return (
    <>
      <Tabs activeKey={activeTab} onChange={setActiveTab} items={items} tabBarExtraContent={<Button type="primary" size="small" icon={<PushpinOutlined />} onClick={onPush} style={{ marginRight: 16 }}>添加到看板</Button>} />
      <Modal title="全屏数据查看" open={isEnlarged} footer={null} onCancel={() => setIsEnlarged(false)} width="80%" bodyStyle={{ height: '70vh', padding: '24px' }} destroyOnClose>
        <ReactECharts ref={enlargedChartRef} option={getEChartsOption()} onEvents={onEvents} style={{ height: '100%', width: '100%' }} notMerge={true} lazyUpdate={true} />
      </Modal>
    </>
  );
}