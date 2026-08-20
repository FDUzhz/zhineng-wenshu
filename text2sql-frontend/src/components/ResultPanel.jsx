/**
 * 查询结果面板组件。
 *
 * 以多标签页形式展示 AI 查询的三类产出：
 * - 图表分析（柱状图/条形图/折线图/饼图，基于 ECharts）
 * - 数据明细（Ant Design Table + CSV 导出）
 * - SQL 源码（查看 + 可选编辑 + 重新执行）
 *
 * 支持图表滚动位置的跨组件同步广播机制：
 * 通过 window 上的自定义事件 echarts-sync-zoom 和 __CHART_ZOOM_CACHE__ 缓存，
 * 实现对话区和看板区同一数据源的图表缩放位置实时联动。
 */
import React, { useState, useRef, useEffect } from 'react';
import { Tabs, Table, Button, Space, Select, Input, message, Modal, Pagination } from 'antd';
import {
  CodeOutlined, TableOutlined, BarChartOutlined,
  DownloadOutlined, PlayCircleOutlined, FileExcelOutlined,
  PushpinOutlined, FullscreenOutlined
} from '@ant-design/icons';
import ReactECharts from 'echarts-for-react';
import axios from 'axios';
import API_BASE from '../config';

export default function ResultPanel({
  artifactId,
  artifactRowCount,
  hydrateFromArtifact = false,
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
  const [focusedEvidence, setFocusedEvidence] = useState(null);
  const [tablePage, setTablePage] = useState(1);
  const [tablePageSize, setTablePageSize] = useState(5);
  const [hydratingRows, setHydratingRows] = useState(false);
  const [remoteTotal, setRemoteTotal] = useState(artifactRowCount || initialData?.length || 0);
  const [remoteOffset, setRemoteOffset] = useState(0);
  const [allRowsLoaded, setAllRowsLoaded] = useState(!hydrateFromArtifact);

  const isTableOnly = localChartType === 'table' || localChartType === 'text_only';
  const [activeTab, setActiveTab] = useState(isTableOnly ? 'data' : 'chart');

  const chartRef = useRef(null);
  const enlargedChartRef = useRef(null);
  const [isEnlarged, setIsEnlarged] = useState(false);

  /**
   * 当前组件实例的唯一标识，用于 echarts-sync-zoom 广播中识别发送者，
   * 防止收到自己发出的事件后形成无限死循环。
   */
  const instanceId = useRef(Math.random().toString(36).substring(2, 9)).current;

  useEffect(() => {
    setLocalSql(initialSql);
    setLocalData(initialData);
    setLocalChartType(initialChartType || 'bar');
    setActiveTab((initialChartType === 'table' || initialChartType === 'text_only') ? 'data' : 'chart');
    setTablePage(1);
    setFocusedEvidence(null);
    setRemoteTotal(artifactRowCount || initialData?.length || 0);
    setRemoteOffset(0);
    setAllRowsLoaded(!hydrateFromArtifact);
  }, [initialSql, initialData, initialChartType, artifactRowCount, hydrateFromArtifact]);

  useEffect(() => {
    if (!artifactId || !hydrateFromArtifact || activeTab === 'chart' || allRowsLoaded) return;
    let cancelled = false;
    const hydrateFirstPage = async () => {
      setHydratingRows(true);
      try {
        const response = await axios.get(`${API_BASE}/api/artifacts/${artifactId}/rows`, {
          params: { offset: 0, limit: 50 }
        });
        if (!cancelled) {
          setLocalData(response.data.rows || []);
          setRemoteTotal(response.data.total || 0);
          setRemoteOffset(0);
        }
      } catch (error) {
        if (!cancelled) message.error(error.response?.data?.detail || '完整数据加载失败，已保留预览结果');
      } finally {
        if (!cancelled) setHydratingRows(false);
      }
    };
    void hydrateFirstPage();
    return () => { cancelled = true; };
  }, [artifactId, hydrateFromArtifact, activeTab, allRowsLoaded]);

  const loadArtifactPage = async (page, pageSize) => {
    if (!artifactId || !hydrateFromArtifact || allRowsLoaded) return;
    const offset = (page - 1) * pageSize;
    setHydratingRows(true);
    try {
      const response = await axios.get(`${API_BASE}/api/artifacts/${artifactId}/rows`, {
        params: { offset, limit: pageSize }
      });
      setLocalData(response.data.rows || []);
      setRemoteTotal(response.data.total || 0);
      setRemoteOffset(offset);
    } catch (error) {
      message.error(error.response?.data?.detail || '该页数据加载失败');
    } finally {
      setHydratingRows(false);
    }
  };

  const loadAllArtifactRows = async () => {
    if (!artifactId || !hydrateFromArtifact || allRowsLoaded) return localData || [];
    setHydratingRows(true);
    try {
      const rows = [];
      let offset = 0;
      let nextOffset = 0;
      do {
        const response = await axios.get(`${API_BASE}/api/artifacts/${artifactId}/rows`, {
          params: { offset, limit: 200 }
        });
        rows.push(...(response.data.rows || []));
        nextOffset = response.data.next_offset;
        offset = nextOffset;
        setRemoteTotal(response.data.total || rows.length);
      } while (nextOffset !== null && nextOffset !== undefined);
      setLocalData(rows);
      setRemoteOffset(0);
      setAllRowsLoaded(true);
      return rows;
    } catch (error) {
      message.error(error.response?.data?.detail || '完整数据加载失败');
      return localData || [];
    } finally {
      setHydratingRows(false);
    }
  };

  useEffect(() => {
    if (activeTab === 'chart' && hydrateFromArtifact && !allRowsLoaded) void loadAllArtifactRows();
    // Loading all rows is intentionally tied to the user's chart view.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, artifactId, hydrateFromArtifact, allRowsLoaded]);

  useEffect(() => {
    const focus = event => {
      const detail = event.detail || {};
      if (!artifactId || detail.artifactId !== artifactId) return;
      const rowIndex = Number.isInteger(detail.rowIndex) ? detail.rowIndex : null;
      setFocusedEvidence({ rowIndex, fieldId: detail.fieldId || null });
      setActiveTab('data');
      if (rowIndex !== null) {
        const evidencePage = Math.floor(rowIndex / tablePageSize) + 1;
        setTablePage(evidencePage);
        if (hydrateFromArtifact && !allRowsLoaded) {
          const offset = (evidencePage - 1) * tablePageSize;
          setHydratingRows(true);
          axios.get(`${API_BASE}/api/artifacts/${artifactId}/rows`, {
            params: { offset, limit: tablePageSize }
          }).then(response => {
            setLocalData(response.data.rows || []);
            setRemoteTotal(response.data.total || 0);
            setRemoteOffset(offset);
            window.setTimeout(() => {
              document.getElementById(`evidence-${artifactId}-${rowIndex}-${detail.fieldId || 'all'}`)
                ?.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
            }, 80);
          }).catch(error => {
            message.error(error.response?.data?.detail || '证据所在数据页加载失败');
          }).finally(() => setHydratingRows(false));
        }
      }
      window.setTimeout(() => {
        document.getElementById(`evidence-${artifactId}-${rowIndex ?? 'all'}-${detail.fieldId || 'all'}`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
      }, 180);
    };
    window.addEventListener('analysis-focus-evidence', focus);
    let pendingTimer;
    let pendingDetail;
    try {
      pendingDetail = JSON.parse(window.sessionStorage.getItem('analysis-evidence-focus') || 'null');
    } catch {
      pendingDetail = null;
    }
    if (pendingDetail?.artifactId === artifactId) {
      pendingTimer = window.setTimeout(() => focus({ detail: pendingDetail }), 0);
    }
    return () => {
      window.removeEventListener('analysis-focus-evidence', focus);
      if (pendingTimer) window.clearTimeout(pendingTimer);
    };
  }, [artifactId, tablePageSize, hydrateFromArtifact, allRowsLoaded]);

  const columns = localData && localData.length > 0
    ? Object.keys(localData[0]).map(key => ({
        title: key,
        dataIndex: key,
        key,
        width: Math.min(Math.max((key.length + 4) * 12, 120), 260),
        ellipsis: true,
        onCell: record => {
          const rowMatches = focusedEvidence?.rowIndex === null || focusedEvidence?.rowIndex === record.__analysisRowIndex;
          const fieldMatches = !focusedEvidence?.fieldId || focusedEvidence.fieldId === key;
          const highlighted = focusedEvidence && rowMatches && fieldMatches;
          return {
            id: highlighted ? `evidence-${artifactId}-${focusedEvidence.rowIndex ?? 'all'}-${focusedEvidence.fieldId || 'all'}` : undefined,
            style: highlighted ? {
              background: '#fff1b8',
              boxShadow: 'inset 0 0 0 2px #faad14',
              transition: 'background 0.25s ease',
            } : undefined,
          };
        },
      }))
    : [];
  const visibleRows = allRowsLoaded || !hydrateFromArtifact
    ? (localData || []).slice((tablePage - 1) * tablePageSize, tablePage * tablePageSize)
    : (localData || []);
  const baseRowIndex = allRowsLoaded || !hydrateFromArtifact
    ? (tablePage - 1) * tablePageSize
    : remoteOffset;
  const indexedData = visibleRows.map((row, index) => ({ ...row, __analysisRowIndex: baseRowIndex + index }));

  /**
   * ECharts dataZoom 事件处理——广播滚动位置到所有监听同一 msgId 的图表实例。
   *
   * 实现原理：
   * 1. 将当前 start/end 写入 window.__CHART_ZOOM_CACHE__[msg_{msgId}]
   * 2. 通过 window.dispatchEvent 触发自定义 echarts-sync-zoom 事件
   * 3. 所有渲染同一数据源的图表组件（包括看板中的副本）收到事件后同步缩放位置
   *
   * @param {Object} params - ECharts datazoom 事件参数，含 start/end 滚动位置
   */
  const handleDataZoom = (params) => {
    let start = params.batch ? params.batch[0].start : params.start;
    let end = params.batch ? params.batch[0].end : params.end;
    if (start !== undefined && end !== undefined && msgId) {
       const cacheKey = `msg_${msgId}`;
       if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};
       const currentCache = window.__CHART_ZOOM_CACHE__[cacheKey];

       // 仅在滚动数值真正发生变化时才广播，阻断无限死循环
       if (!currentCache || currentCache.start !== start || currentCache.end !== end) {
           window.__CHART_ZOOM_CACHE__[cacheKey] = { start, end };
           window.dispatchEvent(new CustomEvent('echarts-sync-zoom', {
             detail: { cacheKey, start, end, senderId: instanceId }
           }));
       }
    }
  };
  const onEvents = { datazoom: handleDataZoom };

  /**
   * 监听来自其他组件（看板等）的 echarts-sync-zoom 广播事件。
   *
   * 当收到属于当前 msgId 的同步事件且发送者不是自己时，
   * 调用 ECharts 实例的 dispatchAction 同步缩放位置。
   */
  useEffect(() => {
    const onSyncZoom = (e) => {
      const { cacheKey, start, end, senderId } = e.detail;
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

  /**
   * 组件挂载或切换到图表标签页时，从缓存恢复上次的滚动位置。
   *
   * 保证用户在对话区和看板之间切换时图表缩放状态不丢失。
   */
  useEffect(() => {
    if (msgId && activeTab === 'chart') {
       const cache = window.__CHART_ZOOM_CACHE__?.[`msg_${msgId}`];
       if (cache) {
         setTimeout(() => {
           chartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
           enlargedChartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
         }, 50);
       }
    }
  }, [msgId, localChartType, localData, activeTab, isEnlarged]);

  /**
   * 根据当前数据和图表类型动态构建 ECharts 配置对象。
   *
   * 自动识别数据中的 X 轴（字符串列）和 Y 轴（数值列），
   * 当数据超过 12 条时自动启用 dataZoom 滑块，
   * 支持 bar / line / pie / horizontal_bar 四种图表类型。
   *
   * @returns {Object} ECharts option 配置对象
   */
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

  /**
   * 将当前图表以 4 倍像素比导出为 PNG 图片并触发浏览器下载。
   */
  const exportChart = () => {
    if (chartRef.current) {
      const base64 = chartRef.current.getEchartsInstance().getDataURL({
        type: 'png',
        pixelRatio: 4,
        backgroundColor: '#fff'
      });
      const link = document.createElement('a');
      link.href = base64;
      link.download = `分析图表_${Date.now()}.png`;
      link.click();
    }
  };

  /**
   * 将当前数据导出为 CSV 文件（UTF-8 BOM 头，兼容 Excel 直接打开）。
   */
  const exportCSV = async () => {
    const exportRows = hydrateFromArtifact && !allRowsLoaded ? await loadAllArtifactRows() : localData;
    if (!exportRows || exportRows.length === 0) return message.warning("没有可导出的数据");
    const keys = Object.keys(exportRows[0]);
    const csvContent = [
      keys.join(','),
      ...exportRows.map(row => keys.map(k => `"${row[k] !== null && row[k] !== undefined ? row[k] : ''}"`).join(','))
    ].join('\n');
    const blob = new Blob(['﻿' + csvContent], { type: 'text/csv;charset=utf-8;' });
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = `data_export_${Date.now()}.csv`; link.click();
    message.success("CSV 导出成功！");
  };

  /**
   * 执行修改后的 SQL 并更新图表数据。
   *
   * 将当前 SQL 文本提交给后端 run_sql 接口，
   * 成功后将返回的数据和图表建议更新到本地状态并通过 onDataUpdate 回调通知父组件。
   */
  const handleRunSQL = async () => {
    if (!localSql.trim()) return message.warning("SQL 不能为空");
    setIsRunning(true);
    try {
      const res = await axios.post(`${API_BASE}/api/run_sql`, {sql: localSql});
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

  /**
   * 切换图表类型，同步更新本地状态并通知父组件。
   */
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
           loading={hydratingRows}
           dataSource={indexedData}
           columns={columns}
           size="small"
           rowClassName={record => focusedEvidence?.rowIndex === record.__analysisRowIndex ? 'analysis-evidence-row' : ''}
           pagination={false}
           scroll={{ x: 'max-content' }}
           sticky={{ offsetHeader: 0 }}
           rowKey={record => record.__analysisRowIndex} />
         <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 12 }}>
           <Pagination
             current={tablePage}
             pageSize={tablePageSize}
             total={hydrateFromArtifact ? remoteTotal : (localData?.length || 0)}
             showSizeChanger
             pageSizeOptions={['5', '10', '20', '50']}
             onChange={(page, pageSize) => {
               setTablePage(page);
               setTablePageSize(pageSize);
               void loadArtifactPage(page, pageSize);
             }}
           />
         </div>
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
