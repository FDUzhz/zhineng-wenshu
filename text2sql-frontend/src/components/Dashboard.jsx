import React, { useState, useEffect, useRef } from 'react';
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

/* ==========================================
 * 辅助组件: 自带独立事件监听与“双写引擎”的 ECharts 容器
 * ========================================== */
const AutoResizeChart = ({ option, cacheKey, backupCacheKey }) => {
  const chartRef = useRef(null);
  const containerRef = useRef(null);
  const instanceId = useRef(Math.random().toString(36).substring(2, 9)).current;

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
    datazoom: (params) => {
      let start = params.batch ? params.batch[0].start : params.start;
      let end = params.batch ? params.batch[0].end : params.end;
      if (start !== undefined && end !== undefined && cacheKey) {
         if (!window.__CHART_ZOOM_CACHE__) window.__CHART_ZOOM_CACHE__ = {};
         
         const currentCache = window.__CHART_ZOOM_CACHE__[cacheKey];
         if (!currentCache || currentCache.start !== start || currentCache.end !== end) {
             // 1. 写入主缓存（可能是聊天级，也可能是快照级）
             window.__CHART_ZOOM_CACHE__[cacheKey] = { start, end };
             
             // 2. 💡 极核修复 1：永远保持对快照的“影子双写”！
             // 这样即使源对话被突然删除，退回到快照状态，坐标也绝对不会重置！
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

  useEffect(() => {
    if (cacheKey && chartRef.current) {
      const cache = window.__CHART_ZOOM_CACHE__?.[cacheKey] || window.__CHART_ZOOM_CACHE__?.[backupCacheKey];
      if (cache) {
        setTimeout(() => {
          chartRef.current?.getEchartsInstance()?.dispatchAction({ type: 'dataZoom', start: cache.start, end: cache.end });
        }, 50);
      }
    }
  }, [cacheKey, option]);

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

  useEffect(() => {
    if (!containerRef.current) return;
    const observer = new ResizeObserver(entries => {
      const visibleWidth = entries[0].contentRect.width;
      if (visibleWidth > 0) setCanvasWidth(Math.max(1440, visibleWidth));
    });
    observer.observe(containerRef.current);
    return () => observer.disconnect();
  }, []);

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

  const handleRenameTab = (id, newName) => {
    setDashboards(prev => prev.map(db => db.id === id ? { ...db, name: newName } : db));
  };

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

  const handleRemoveWidget = (widgetId) => {
    setDashboards(prev => prev.map(db => {
      if (db.id === activeKey) return { ...db, items: db.items.filter(item => item.id !== widgetId) };
      return db;
    }));
  };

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

  // DOM 破界全景测算与自适应导出 (修复左右截断)
  // 自动捕获最左、最右、最上、最下极限边界
  const exportToPDF = async () => {
    if (!exportRef.current) return;
    setIsExporting(true);
    message.loading({ content: '正在智能测算图表极限边界，生成全景超清 PDF...', key: 'pdf_export', duration: 0 });

    try {
      const element = exportRef.current;
      const parent = element.parentElement; 
      
      // 1. 记录原来的滚动位置和样式（包含原本的 minHeight: 100%）
      const originalStyle = element.style.cssText;
      const originalParentStyle = parent.style.cssText;
      const originalScrollY = window.scrollY;
      const originalScrollX = window.scrollX;
      const originalParentScrollTop = parent.scrollTop;
      const originalParentScrollLeft = parent.scrollLeft;

      // 2. 强行解除所有的滚动偏移，锁死在绝对左上角(0,0)
      window.scrollTo(0, 0);
      parent.scrollTo(0, 0);

      // 3. 强行把父级和自己的 overflow 设为 visible，彻底解除物理裁剪！
      parent.style.overflow = 'visible';
      element.style.overflow = 'visible';
      element.style.position = 'absolute';
      element.style.top = '0px';
      element.style.left = '0px';
      element.style.zIndex = '9999';
      
      element.style.minHeight = 'auto';

      // 4. 等待浏览器应用滚动重置和样式
      await new Promise(resolve => setTimeout(resolve, 150));

      // 5. 测算真实的极限物理边界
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
        // 宽度保持不变（避免网格被挤压变形），高度贴合最后一张卡片
        targetWidth = Math.max(element.clientWidth, maxRight + 40);
        targetHeight = maxBottom + 40; 
      }

      // 强制把容器设为我们算出的精准像素尺寸！
      element.style.width = `${targetWidth}px`;
      element.style.height = `${targetHeight}px`;

      // 给 ECharts 画布一些重绘自适应的时间
      await new Promise(resolve => setTimeout(resolve, 350));

      // 6. html2canvas 拍照：使用 4倍 超采样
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

      // 7. 瞬间在肉眼不可见的 1 毫秒内复原所有状态，用户完全无感
      element.style.cssText = originalStyle;
      parent.style.cssText = originalParentStyle;
      window.scrollTo(originalScrollX, originalScrollY);
      parent.scrollTo(originalParentScrollLeft, originalParentScrollTop);

      // 8. 存入自适应长宽比例的 PDF (智能横竖版)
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
      const columns = Object.keys(widget.data[0]).map(k => ({ title: k, dataIndex: k, key: k }));
      return <Table dataSource={widget.data} columns={columns} size="small" pagination={false} rowKey={(_, i) => i} scroll={{ y: 220 }} />;
    }

    // 💡 如果源存在且未断开、未被删(isOrphaned)，绑定聊天频道；否则绑定自己的快照频道
    const backupCacheKey = `widget_${widget.id}`;
    const currentCacheKey = widget.isSynced && !widget.isOrphaned && widget.source ? `msg_${widget.source.msgId}` : backupCacheKey;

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
          // 💡 极核修复 3：边缘全面内收 8%，防止滚动条和 Y 轴标签被切断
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

      <Modal title="📥 从历史对话拉取数据分析" open={isHistoryModalVisible} onCancel={() => setIsHistoryModalVisible(false)} footer={null} width={900} bodyStyle={{ display: 'flex', height: '600px', padding: 0 }}>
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