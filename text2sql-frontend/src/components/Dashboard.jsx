/**
 * 数据看板（Dashboard）组件。
 *
 * 提供可拖拽的自由布局图表看板功能：
 * - 多标签页看板管理（新建/重命名/删除标签页）
 * - react-grid-layout 自由拖拽/缩放卡片布局
 * - 从历史对话中拉取图表到看板
 * - 图表与源对话的实时联动/固定快照双模式切换
 * - 全景 PDF 导出（html2canvas + jsPDF）
 * - ECharts 图表在多个容器间的缩放位置跨组件同步
 *
 * 图表同步机制（"双写引擎"）：
 * 每个图表有两个缓存键——主缓存（对应源对话消息的 msg_{msgId}）
 * 和影子快照缓存（widget_{widgetId}）。当用户断开实时联动时，
 * 快照缓存保留当前缩放位置，防止退回后坐标重置。
 */
import React, { useState, useEffect, useId, useRef } from 'react';
import { Table, Card, Button, Empty, Tabs, Modal, List, message, Tag, Space, Tooltip } from 'antd';
import {
  DeleteOutlined, PrinterOutlined, AppstoreAddOutlined,
  MessageOutlined, PlusOutlined, PushpinOutlined, LinkOutlined,
  FullscreenOutlined, DisconnectOutlined
} from '@ant-design/icons';
import ReactECharts from 'echarts-for-react';
import ReactGridLayout from 'react-grid-layout';
import html2canvas from 'html2canvas';
import { jsPDF } from 'jspdf';

import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

const GridLayout = ReactGridLayout.default || ReactGridLayout;

/**
 * 自适应尺寸的 ECharts 图表容器组件。
 *
 * 核心特性：
 * - 使用 ResizeObserver 监听容器尺寸变化并自动调用 ECharts resize
 * - 通过 window 自定义事件实现同一数据源的多图表滚动位置同步
 * - 双写缓存引擎：主缓存 key（实时联动） + 备份缓存 key（快照固化），
 *   确保断开联动后快照缓存保留当前坐标
 *
 * @param {Object}   option          - ECharts 配置对象
 * @param {string}   cacheKey        - 主缓存键（通常为 msg_{msgId}，用于实时联动）
 * @param {string}   backupCacheKey  - 影子快照缓存键（通常为 widget_{widgetId}）
 */
const AutoResizeChart = ({ option, cacheKey, backupCacheKey }) => {
  const chartRef = useRef(null);
  const containerRef = useRef(null);
  const instanceId = useId();

  // ResizeObserver 监听容器尺寸变化，驱动 ECharts 自适应重绘
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(() => {
      if (chartRef.current) chartRef.current.getEchartsInstance()?.resize();
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  const onEvents = {
    /**
     * dataZoom 事件处理——双写缓存并广播缩放位置。
     *
     * 同时写入主缓存和备份快照缓存，确保即使源对话被删除，
     * 退回到快照状态时坐标也不会重置。
     */
    datazoom: (params) => {
      let start = params.batch ? params.batch[0].start : params.start;
      let end = params.batch ? params.batch[0].end : params.end;
      if (start !== undefined && end !== undefined && cacheKey) {
         if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};

         const currentCache = window.__CHART_ZOOM_CACHE__[cacheKey];
         if (!currentCache || currentCache.start !== start || currentCache.end !== end) {
             window.__CHART_ZOOM_CACHE__[cacheKey] = { start, end };

             // 影子双写：保持对快照缓存的同步更新
             if (backupCacheKey && backupCacheKey !== cacheKey) {
               window.__CHART_ZOOM_CACHE__[backupCacheKey] = { start, end };
             }

             window.dispatchEvent(new CustomEvent('echarts-sync-zoom', {
               detail: { cacheKey, start, end, senderId: instanceId }
             }));
         }
      }
    }
  };

  // 监听跨组件同步广播
  useEffect(() => {
    const onSyncZoom = (e) => {
      const { cacheKey: eventCacheKey, start, end, senderId } = e.detail;
      if (eventCacheKey === cacheKey && senderId !== instanceId) {
        chartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start, end });
      }
    };
    window.addEventListener('echarts-sync-zoom', onSyncZoom);
    return () => window.removeEventListener('echarts-sync-zoom', onSyncZoom);
  }, [cacheKey, instanceId]);

  // 挂载时从缓存恢复缩放位置
  useEffect(() => {
    if (cacheKey && chartRef.current) {
      const cache = window.__CHART_ZOOM_CACHE__?.[cacheKey] || window.__CHART_ZOOM_CACHE__?.[backupCacheKey];
      if (cache) {
        setTimeout(() => {
          chartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
        }, 50);
      }
    }
  }, [backupCacheKey, cacheKey, option]);

  return (
    <div
      className="echarts-container"
      ref={containerRef}
      style={{ width: '100%', height: '100%', overflow: 'hidden' }}
      onMouseDown={e => e.stopPropagation()}
      onMouseMove={e => e.stopPropagation()}
      onTouchStart={e => e.stopPropagation()}
      onPointerDown={e => e.stopPropagation()}
    >
      <ReactECharts ref={chartRef} option={option} onEvents={onEvents} style={{ height: '100%', width: '100%' }} notMerge={true} lazyUpdate={true} />
    </div>
  );
};

/**
 * Dashboard 主组件。
 *
 * 管理多个看板标签页，每个看板包含可拖拽的图表卡片网格。
 * 支持从对话历史拉取图表、实时联动/固定快照切换、PDF 全景导出。
 */
export default function Dashboard({ dashboards, setDashboards, sessions, onJumpToChat, onResurrectWidget }) {
  const containerRef = useRef(null);
  const exportRef = useRef(null);

  const [canvasWidth, setCanvasWidth] = useState(1440);
  const [activeKey, setActiveKey] = useState(dashboards[0]?.id);
  const [isHistoryModalVisible, setIsHistoryModalVisible] = useState(false);
  const [selectedSessionId, setSelectedSessionId] = useState(null);
  const [enlargedWidget, setEnlargedWidget] = useState(null);
  const [isExporting, setIsExporting] = useState(false);

  const currentDashboard = dashboards.find(db => db.id === activeKey) || { items: [] };

  /**
   * ResizeObserver 监听容器宽度变化，动态更新 react-grid-layout 的画布宽度。
   * 最小宽度为 1440px，确保小屏幕上网格不被挤压变形。
   */
  useEffect(() => {
    if (!containerRef.current) return;
    const observer = new ResizeObserver(entries => {
      const visibleWidth = entries[0].contentRect.width;
      if (visibleWidth > 0) setCanvasWidth(Math.max(1440, visibleWidth));
    });
    observer.observe(containerRef.current);
    return () => observer.disconnect();
  }, []);

  /**
   * 看板标签页编辑处理——新建或删除标签页。
   *
   * @param {string} targetKey - 目标标签页 key
   * @param {string} action     - "add" 或 "remove"
   */
  const onEditTabs = (targetKey, action) => {
    if (action === 'add') {
      const newId = `db_${Date.now()}`;
      setDashboards([...dashboards, { id: newId, name: `新看板 ${dashboards.length + 1}`, items: [] }]);
      setActiveKey(newId);
    } else if (action === 'remove') {
      if (dashboards.length === 1) return message.warning("至少保留一个看板");
      const newDashboards = dashboards.filter(db => db.id !== targetKey);
      setDashboards(newDashboards);
      if (activeKey === targetKey) setActiveKey(newDashboards[0].id);
    }
  };

  /**
   * 重命名看板标签页（contentEditable 失焦触发）。
   */
  const handleRenameTab = (id, newName) => {
    setDashboards(prev => prev.map(db => db.id === id ? { ...db, name: newName } : db));
  };

  /**
   * react-grid-layout 布局变更回调——将新的位置/尺寸回写到看板数据。
   */
  const onLayoutChange = (newLayout) => {
    setDashboards(prev => prev.map(db => {
      if (db.id === activeKey) {
        const updatedItems = db.items.map(item => {
          const matched = newLayout.find(l => l.i === item.id);
          return matched ? { ...item, layout: matched } : item;
        });
        return { ...db, items: updatedItems };
      }
      return db;
    }));
  };

  /**
   * 从当前看板中移除指定图表卡片。
   */
  const handleRemoveWidget = (widgetId) => {
    setDashboards(prev => prev.map(db => {
      if (db.id === activeKey) return { ...db, items: db.items.filter(item => item.id !== widgetId) };
      return db;
    }));
  };

  /**
   * 切换图表卡片的实时联动/固定快照模式。
   *
   * 实时联动（isSynced=true）：图表跟随源对话消息的最新数据和图表类型
   * 固定快照（isSynced=false）：图表数据冻结，与源断开关系，保留缩放缓存
   */
  const toggleSyncStatus = (widgetId) => {
    setDashboards(prevDashboards => prevDashboards.map(db => {
      if (db.id === activeKey) {
        return {
          ...db,
          items: db.items.map(item => {
            if (item.id === widgetId) {
              const newSyncedState = !item.isSynced;
              let updatedWidget = { ...item, isSynced: newSyncedState };

              if (newSyncedState && item.source) {
                const session = sessions.find(s => s.id === item.source.sessionId);
                if (session) {
                  const msg = session.messages.find(m => m.id === item.source.msgId);
                  if (msg) {
                    updatedWidget.chartType = msg.chart_suggestion;
                    updatedWidget.sql = msg.sql;
                    updatedWidget.data = msg.data;
                  }
                }
              } else if (!newSyncedState && item.source) {
                // 切换为快照时，备份当前缩放缓存到 widget 专属键
                const syncCacheKey = `msg_${item.source.msgId}`;
                const snapCacheKey = `widget_${item.id}`;
                if (window.__CHART_ZOOM_CACHE__?.[syncCacheKey]) {
                  if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};
                  window.__CHART_ZOOM_CACHE__[snapCacheKey] = { ...window.__CHART_ZOOM_CACHE__[syncCacheKey] };
                }
              }
              return updatedWidget;
            }
            return item;
          })
        };
      }
      return db;
    }));
  };

  /**
   * 从对话消息中查找图表的标题。
   *
   * 优先使用系统消息自带的 title 字段，
   * 否则向前追溯最近一条用户消息的 content 作为标题。
   */
  const getChartTitle = (session, msg) => {
    if (msg.title) return msg.title;
    const msgIndex = session.messages.findIndex(m => m.id === msg.id);
    let chartTitle = "数据洞察";
    for (let i = msgIndex - 1; i >= 0; i--) {
      if (session.messages[i].role === 'user') {
        chartTitle = session.messages[i].content;
        break;
      }
    }
    return chartTitle;
  };

  /**
   * 从历史对话中拉取单个图表到当前看板。
   *
   * 根据数据类型自动计算卡片尺寸（大数据集用更大网格），
   * 新卡片默认设为固定快照模式（isSynced: false）。
   */
  const handleAddFromHistory = (msg, title) => {
    let originalQuestion = title;
    const session = sessions.find(s => s.id === selectedSessionId);
    if (session) {
      const msgIndex = session.messages.findIndex(m => m.id === msg.id);
      for (let i = msgIndex - 1; i >= 0; i--) {
        if (session.messages[i].role === 'user') {
          originalQuestion = session.messages[i].content;
          break;
        }
      }
    }

    const isText = msg.chart_suggestion === 'text_only' || msg.chart_suggestion === 'table';
    const dataLength = msg.data ? msg.data.length : 0;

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

    const newWidget = {
      id: `widget_${Date.now()}`,
      title: title,
      originalQuestion: originalQuestion,
      chartType: msg.chart_suggestion,
      data: msg.data,
      sql: msg.sql,
      isSynced: false,
      source: { sessionId: selectedSessionId, msgId: msg.id },
      layout: { i: `widget_${Date.now()}`, x: (currentDashboard.items.length * widgetW) % 12, y: Infinity, w: widgetW, h: widgetH }
    };

    setDashboards(prev => prev.map(db => {
      if (db.id === activeKey) return { ...db, items: [...db.items, newWidget] };
      return db;
    }));
    message.success("已成功添加到看板！");
  };

  /**
   * 将当前看板所有图表导出为全景 PDF。
   *
   * 实现流程（DOM 破界全景测算）：
   * 1. 临时解除父级和自身的 overflow 裁剪，将容器定位到 (0,0)
   * 2. 遍历所有卡片获取真实边界，计算全景尺寸
   * 3. 通过 html2canvas 以 2 倍超采样渲染为 Canvas
   * 4. 瞬间复原所有原始样式（用户无感）
   * 5. 将 Canvas 转为 JPEG 嵌入自适应横竖版的 jsPDF 实例
   */
  const exportToPDF = async () => {
    if (!exportRef.current) return;
    setIsExporting(true);
    message.loading({ content: '正在智能测算图表极限边界，生成全景超清 PDF...', key: 'pdf_export', duration: 0 });

    try {
      const element = exportRef.current;
      const parent = element.parentElement;

      const originalStyle = element.style.cssText;
      const originalParentStyle = parent.style.cssText;
      const originalScrollY = window.scrollY;
      const originalScrollX = window.scrollX;
      const originalParentScrollTop = parent.scrollTop;
      const originalParentScrollLeft = parent.scrollLeft;

      window.scrollTo(0, 0);
      parent.scrollTo(0, 0);

      parent.style.overflow = 'visible';
      element.style.overflow = 'visible';
      element.style.position = 'absolute';
      element.style.top = '0px';
      element.style.left = '0px';
      element.style.zIndex = '9999';

      element.style.minHeight = 'auto';

      await new Promise(resolve => setTimeout(resolve, 150));

      const containerRect = element.getBoundingClientRect();
      const cards = element.querySelectorAll('.react-grid-item');
      let maxRight = 0;
      let maxBottom = 0;

      cards.forEach(card => {
        const rect = card.getBoundingClientRect();
        const rightEdge = rect.right - containerRect.left;
        const bottomEdge = rect.bottom - containerRect.top;

        if (rightEdge > maxRight) maxRight = rightEdge;
        if (bottomEdge > maxBottom) maxBottom = bottomEdge;
      });

      let targetWidth = element.clientWidth;
      let targetHeight = element.clientHeight;

      if (cards.length > 0) {
        targetWidth = Math.max(element.clientWidth, maxRight + 40);
        targetHeight = maxBottom + 40;
      }

      element.style.width = `${targetWidth}px`;
      element.style.height = `${targetHeight}px`;

      await new Promise(resolve => setTimeout(resolve, 350));

      const canvas = await html2canvas(element, {
        scale: 2,
        useCORS: true,
        backgroundColor: '#f5f7fa',
        width: targetWidth,
        height: targetHeight,
        windowWidth: targetWidth,
        windowHeight: targetHeight,
        x: 0,
        y: 0
      });

      // 瞬间复原所有原始样式，用户完全无感
      element.style.cssText = originalStyle;
      parent.style.cssText = originalParentStyle;
      window.scrollTo(originalScrollX, originalScrollY);
      parent.scrollTo(originalParentScrollLeft, originalParentScrollTop);

      const imgData = canvas.toDataURL('image/jpeg', 0.95);
      const pdfWidth = canvas.width / 2;
      const pdfHeight = canvas.height / 2;

      const pdf = new jsPDF(pdfWidth > pdfHeight ? 'l' : 'p', 'px', [pdfWidth, pdfHeight]);
      pdf.addImage(imgData, 'JPEG', 0, 0, pdfWidth, pdfHeight);
      pdf.save(`${currentDashboard.name}_全景数据报告_${new Date().toISOString().slice(0,10)}.pdf`);

      message.success({ content: '全景 PDF 导出成功！', key: 'pdf_export', duration: 3 });
    } catch (error) {
      console.error(error);
      message.error({ content: '导出失败，请检查图表数据或稍后重试', key: 'pdf_export', duration: 3 });
    } finally {
      setIsExporting(false);
    }
  };

  /**
   * 根据卡片类型渲染对应的内容区。
   *
   * - table / text_only：渲染 Ant Design Table 或单值展示
   * - 图表类型：渲染 AutoResizeChart（含缩放同步双写引擎）
   *
   * 缓存键策略：
   * - 实时联动 + 源存在 → msg_{source.msgId}
   * - 固定快照或源已删除 → widget_{widget.id}
   */
  const renderWidgetContent = (widget) => {
    if (widget.chartType === 'table' || widget.chartType === 'text_only') {
      if (!widget.data || widget.data.length === 0) return <div style={{ color: '#888', textAlign: 'center', marginTop: 20 }}>暂无数据</div>;
      if (widget.chartType === 'text_only' && widget.data.length === 1) {
        const keys = Object.keys(widget.data[0]);
        return (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '100%' }}>
            <div style={{ fontSize: '36px', fontWeight: 'bold', color: '#1677ff' }}>{widget.data[0][keys[0]]}</div>
            <div style={{ color: '#888', marginTop: '8px' }}>{keys[0]}</div>
          </div>
        );
      }
      const columns = Object.keys(widget.data[0]).map(k => ({
        title: k,
        dataIndex: k,
        key: k,
        width: Math.min(Math.max((k.length + 4) * 12, 100), 240),
        ellipsis: true,
      }));
      return <Table dataSource={widget.data} columns={columns} size="small" pagination={false} rowKey={(_, i) => i} scroll={{ x: 'max-content', y: 220 }} />;
    }

    const backupCacheKey = `widget_${widget.id}`;
    const currentCacheKey = widget.isSynced && !widget.isOrphaned && widget.source ? `msg_${widget.source.msgId}` : backupCacheKey;

    /**
     * 动态构建 ECharts 配置——根据卡片绑定的数据自动推断维度和指标。
     *
     * 支持 bar / line / pie / horizontal_bar 四种图表类型，
     * 数据超过 12 条时自动启用 dataZoom 滑块。
     */
    const getOption = () => {
      const data = widget.data;
      if (!data || data.length === 0) return {};

      const keys = Object.keys(data[0]);
      const xAxisKey = keys.find(k => typeof data[0][k] === 'string' && isNaN(Number(data[0][k]))) || keys[0];

      let yAxisKeys = keys.filter(key => {
        if (key === xAxisKey) return false;
        const testVal = data[0][key];
        return typeof testVal === 'number' || (typeof testVal === 'string' && !isNaN(parseFloat(testVal)));
      });

      if (yAxisKeys.length === 0 && keys.length > 1) yAxisKeys = [keys.find(k => k !== xAxisKey) || keys[1]];
      else if (yAxisKeys.length === 0) yAxisKeys = [keys[0]];

      const cleanData = data.map(row => {
        const newRow = { ...row };
        yAxisKeys.forEach(k => { newRow[k] = parseFloat(newRow[k]) || 0; });
        return newRow;
      });

      const xData = cleanData.map(item => item[xAxisKey]);
      const chartType = widget.chartType || 'bar';

      const dataThreshold = 12;
      const showDataZoom = cleanData.length > dataThreshold;
      const zoomEndPercent = Math.max(1, Math.floor((dataThreshold / cleanData.length) * 100));

      const cache = window.__CHART_ZOOM_CACHE__?.[currentCacheKey] || window.__CHART_ZOOM_CACHE__?.[backupCacheKey];
      const initialStart = cache ? cache.start : 0;
      const initialEnd = cache ? cache.end : zoomEndPercent;

      if (chartType === 'pie') {
        return {
          tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
          legend: { top: 0, left: 'center', type: 'scroll', width: '90%' },
          series: [{
            type: 'pie', radius: '45%', center: ['50%', '55%'],
            labelLayout: { hideOverlap: true },
            labelLine: { length: 10, length2: 10 },
            data: cleanData.map(item => ({ name: item[xAxisKey], value: item[yAxisKeys[0]] }))
          }]
        };
      }

      const isHorizontal = chartType === 'horizontal_bar';
      const actualChartType = isHorizontal ? 'bar' : chartType;
      const seriesData = yAxisKeys.map(key => ({
        name: key, type: actualChartType, data: cleanData.map(item => item[key]),
        label: { show: isHorizontal, position: 'right' }
      }));

      if (isHorizontal) {
        return {
          tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
          legend: { data: yAxisKeys, top: 0, type: 'scroll' },
          grid: { left: '8%', right: showDataZoom ? 55 : 20, bottom: '8%', top: 40, containLabel: true },
          xAxis: { type: 'value' },
          yAxis: {
            type: 'category', data: xData,
            axisLabel: { interval: 0, rotate: 45, width: 80, overflow: 'truncate', hideOverlap: true },
            inverse: true
          },
          dataZoom: showDataZoom ? [
            { type: 'slider', yAxisIndex: 0, right: 15, width: 20, top: 40, bottom: 25, start: initialStart, end: initialEnd, brushSelect: false }
          ] : [],
          series: seriesData
        };
      }

      return {
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        legend: { data: yAxisKeys, top: 0, type: 'scroll' },
        grid: { left: '8%', right: 20, bottom: showDataZoom ? 60 : 30, top: 40, containLabel: true },
        xAxis: {
          type: 'category', data: xData,
          axisLabel: { interval: 'auto', rotate: 45, overflow: 'truncate', width: 60, hideOverlap: true }
        },
        yAxis: { type: 'value' },
        dataZoom: showDataZoom ? [
          { type: 'slider', xAxisIndex: 0, bottom: 15, height: 20, left: '8%', right: '8%', start: initialStart, end: initialEnd, brushSelect: false }
        ] : [],
        series: seriesData
      };
    };

    return <AutoResizeChart option={getOption()} cacheKey={currentCacheKey} backupCacheKey={backupCacheKey} />;
  };

  return (
    <div style={{ padding: '0 10px', height: '100%', display: 'flex', flexDirection: 'column' }}>
      <Tabs type="editable-card" onChange={setActiveKey} activeKey={activeKey} onEdit={onEditTabs}
        items={dashboards.map(db => ({ key: db.id, label: (<span contentEditable suppressContentEditableWarning onBlur={(e) => handleRenameTab(db.id, e.target.innerText)} style={{ padding: '0 4px', outline: 'none' }}>{db.name}</span>)}))}
      />

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <Space><Button type="primary" icon={<AppstoreAddOutlined />} onClick={() => setIsHistoryModalVisible(true)}>从历史对话拉取图表</Button></Space>
        {currentDashboard.items.length > 0 && (<Button icon={<PrinterOutlined />} onClick={exportToPDF} loading={isExporting}>导出看板报告 (PDF)</Button>)}
      </div>

      <div ref={containerRef} style={{ flex: 1, overflow: 'auto', paddingBottom: '20px' }}>
        <div ref={exportRef} style={{ padding: '10px', background: '#f5f7fa', minHeight: '100%' }}>
          {canvasWidth === 0 ? null : (
            currentDashboard.items.length === 0 ? (
              <Empty description="当前看板空空如也，点击上方按钮从历史记录中拉取图表吧！" style={{ marginTop: 100 }} />
            ) : (
              <GridLayout
                className="layout" layout={currentDashboard.items.map(i => i.layout)} cols={12} rowHeight={40} width={canvasWidth} onLayoutChange={onLayoutChange} draggableHandle=".drag-handle"
                draggableCancel=".echarts-container, canvas"
              >
                {currentDashboard.items.map(item => (
                  <div key={item.id} style={{ background: '#fff', borderRadius: '8px' }}>
                    <Card
                      size="small" onDoubleClick={(e) => { e.stopPropagation(); if (item.isOrphaned && onResurrectWidget) onResurrectWidget(item); else if (onJumpToChat && item.source) onJumpToChat(item.source.sessionId, item.source.msgId); }}
                      title={<Tooltip title={item.isOrphaned ? "双击唤醒此图表" : "双击可跳转到关联的对话记录"}><div className="drag-handle" style={{ cursor: 'move', width: '100%', display: 'flex', alignItems: 'center', gap: '8px' }}><span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: item.isOrphaned ? '#888' : 'inherit' }}>{item.title}</span>{item.isOrphaned ? <Tag color="error">源对话已删</Tag> : (item.isSynced ? <Tag color="green">实时联动</Tag> : <Tag color="default">固定快照</Tag>)}</div></Tooltip>}
                      extra={
                        <Space size="middle">
                          {item.isOrphaned ? (<Tooltip title="源对话已删除。点击可「复活」此图表。"><Button type="text" size="small" onClick={() => onResurrectWidget(item)} className="resurrect-btn"><DisconnectOutlined style={{ color: '#ff4d4f' }} /></Button></Tooltip>) : (<Tooltip title={item.isSynced ? "当前与源对话实时联动。点击可固定数据。" : "当前为固定快照。点击可与源对话实时联动。"}><Button type="text" size="small" onClick={() => toggleSyncStatus(item.id)}>{item.isSynced ? <LinkOutlined style={{ color: '#52c41a' }} /> : <PushpinOutlined />}</Button></Tooltip>)}
                          <Tooltip title="全屏查看图表"><Button type="text" size="small" onClick={() => setEnlargedWidget(item)}><FullscreenOutlined /></Button></Tooltip>
                          <Button type="text" danger icon={<DeleteOutlined />} size="small" onClick={() => handleRemoveWidget(item.id)} />
                        </Space>
                      }
                      style={{ height: '100%', display: 'flex', flexDirection: 'column', boxShadow: '0 2px 8px rgba(0,0,0,0.08)' }} bodyStyle={{ flex: 1, overflow: 'hidden', position: 'relative', padding: '12px' }}
                    >
                      {renderWidgetContent(item)}
                    </Card>
                  </div>
                ))}
              </GridLayout>
            )
          )}
        </div>
      </div>

      <Modal title={<div style={{ fontSize: '18px', fontWeight: 'bold' }}>{enlargedWidget?.title}</div>} open={!!enlargedWidget} footer={null} onCancel={() => setEnlargedWidget(null)} width="80%" bodyStyle={{ height: '70vh', padding: '24px', position: 'relative' }} destroyOnClose>
        {enlargedWidget && renderWidgetContent(enlargedWidget)}
      </Modal>

      <Modal title="从历史对话拉取数据分析" open={isHistoryModalVisible} onCancel={() => setIsHistoryModalVisible(false)} footer={null} width={1100} bodyStyle={{ display: 'flex', height: '600px', padding: 0 }}>
        <div style={{ width: '250px', borderRight: '1px solid #f0f0f0', overflowY: 'auto', padding: '10px 0' }}>
          <List size="small" dataSource={sessions} renderItem={session => (<List.Item onClick={() => setSelectedSessionId(session.id)} style={{ cursor: 'pointer', padding: '12px 16px', background: selectedSessionId === session.id ? '#e6f4ff' : 'transparent', borderLeft: selectedSessionId === session.id ? '3px solid #1677ff' : '3px solid transparent' }}><Space><MessageOutlined style={{ color: '#888' }} /> {session.title}</Space></List.Item>)} />
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: '24px', background: '#f5f7fa' }}>
          {!selectedSessionId ? (<Empty description="请先在左侧选择一个对话" style={{ marginTop: 150 }} />) : (<List dataSource={(sessions.find(s => s.id === selectedSessionId)?.messages || []).filter(m => m.sql && m.data && m.data.length > 0)} locale={{ emptyText: "该对话中没有生成任何图表或数据" }} renderItem={msg => {
                const isText = msg.chart_suggestion === 'text_only' || msg.chart_suggestion === 'table';
                const chartTitle = getChartTitle(sessions.find(s => s.id === selectedSessionId), msg);
                return (
                  <Card size="small" style={{ marginBottom: 20, borderRadius: 12, boxShadow: '0 4px 12px rgba(0,0,0,0.05)' }} bodyStyle={{ padding: '16px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 16 }}>
                      <div><Tag color={isText ? 'blue' : 'green'}>{isText ? '核心数值' : '图表分析'}</Tag><strong style={{ fontSize: '15px', marginLeft: 8 }}>{chartTitle}</strong><div style={{ color: '#888', fontSize: '12px', marginTop: 8 }}>SQL 概览: {msg.sql.substring(0, 60)}...</div></div>
                      <Button type="primary" icon={<PlusOutlined />} onClick={() => handleAddFromHistory(msg, chartTitle)}>拉取到当前看板</Button>
                    </div>
                    <div style={{ height: isText ? '120px' : '280px', background: '#fff', border: '1px solid #f0f0f0', borderRadius: '8px', padding: '10px', position: 'relative' }}>{renderWidgetContent({ data: msg.data, chartType: msg.chart_suggestion }, true)}</div>
                  </Card>
                );
              }} />)}
        </div>
      </Modal>
    </div>
  );
}
