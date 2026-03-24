import React, { useState, useEffect, useRef } from 'react';
import { Table, Card, Button, Statistic, Empty, Tabs, Modal, List, message, Tag, Space, Tooltip } from 'antd';
import { 
  DeleteOutlined, PrinterOutlined, AppstoreAddOutlined, 
  MessageOutlined, PlusOutlined, PushpinOutlined, LinkOutlined,
  FullscreenOutlined, ApiOutlined, DisconnectOutlined// 新增：全屏放大图标
} from '@ant-design/icons';
import ReactECharts from 'echarts-for-react';
import ReactGridLayout from 'react-grid-layout';
import html2canvas from 'html2canvas'; // 新增：网页截图引擎
import { jsPDF } from 'jspdf';         // 新增：PDF 生成引擎

import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

const GridLayout = ReactGridLayout.default || ReactGridLayout;

const AutoResizeChart = ({ option }) => {
  const chartRef = useRef(null);
  const containerRef = useRef(null);
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(() => {
      if (chartRef.current) {
        const inst = chartRef.current.getEchartsInstance();
        if (inst) inst.resize();
      }
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={containerRef} style={{ width: '100%', height: '100%', overflow: 'hidden' }}>
      <ReactECharts ref={chartRef} option={option} style={{ height: '100%', width: '100%' }} notMerge={true} lazyUpdate={true} />
    </div>
  );
};

export default function Dashboard({ dashboards, setDashboards, sessions, onJumpToChat, onResurrectWidget }) {
  const containerRef = useRef(null);
  // 用于 PDF 导出的专属 Ref
  const exportRef = useRef(null); 
  
  const [canvasWidth, setCanvasWidth] = useState(1440); 
  const [activeKey, setActiveKey] = useState(dashboards[0]?.id);

  const [isHistoryModalVisible, setIsHistoryModalVisible] = useState(false);
  const [selectedSessionId, setSelectedSessionId] = useState(null);

  // 全屏放大图表的状态
  const [enlargedWidget, setEnlargedWidget] = useState(null);
  // PDF 导出加载状态
  const [isExporting, setIsExporting] = useState(false);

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
      if (dashboards.length === 1) return message.warning("至少保留一个看板哦！");
      const newDashboards = dashboards.filter(db => db.id !== targetKey);
      setDashboards(newDashboards);
      if (activeKey === targetKey) setActiveKey(newDashboards[0].id);
    }
  };

  const handleRenameTab = (id, newName) => {
    setDashboards(prev => prev.map(db => db.id === id ? { ...db, name: newName } : db));
  };

  const currentDashboard = dashboards.find(db => db.id === activeKey) || { items: [] };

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

  // === 看板图表的快照切换逻辑 ===
  const toggleSyncStatus = (widgetId) => {
    setDashboards(prevDashboards => prevDashboards.map(db => {
      if (db.id === activeKey) {
        return {
          ...db,
          items: db.items.map(item => {
            if (item.id === widgetId) {
              const newSyncedState = !item.isSynced;
              let updatedWidget = { ...item, isSynced: newSyncedState };

              // 当用户【解除快照】(开启实时联动) 时，去 sessions 里抓取最新数据覆盖自己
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
      widgetW = 1; widgetH = 1; 
    } else {
      if (dataLength > 15) { widgetW = 6; widgetH = 3; } 
      else if (dataLength > 6) { widgetW = 3; widgetH = 3; } 
      else { widgetW = 2; widgetH = 2; }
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

  // 导出 PDF 大屏报告
  const exportToPDF = async () => {
    if (!exportRef.current) return;
    setIsExporting(true);
    message.loading({ content: '正在生成高清 PDF 报告...', key: 'pdf_export' });

    try {
      // 捕获真实 DOM
      const canvas = await html2canvas(exportRef.current, {
        scale: 2, // 2倍超高清采样
        useCORS: true,
        backgroundColor: '#f5f7fa',
      });
      
      const imgData = canvas.toDataURL('image/png');
      const pdf = new jsPDF('l', 'mm', 'a4'); // 'l' 是横向，非常适合数据看板
      const pdfWidth = pdf.internal.pageSize.getWidth();
      const pdfHeight = pdf.internal.pageSize.getHeight();
      
      const canvasRatio = canvas.height / canvas.width;
      const pdfRatio = pdfHeight / pdfWidth;
      
      let imgWidth = pdfWidth;
      let imgHeight = pdfWidth * canvasRatio;
      
      // 如果大屏特别长，自适应缩小以放在一页内，或者按需分页（这里做单页适应）
      if (imgHeight > pdfHeight) {
        imgHeight = pdfHeight;
        imgWidth = pdfHeight / canvasRatio;
      }
      
      // 居中放置
      const x = (pdfWidth - imgWidth) / 2;
      const y = (pdfHeight - imgHeight) / 2;
      
      pdf.addImage(imgData, 'PNG', x, y, imgWidth, imgHeight);
      pdf.save(`${currentDashboard.name}_数据报告_${new Date().toISOString().slice(0,10)}.pdf`);
      
      message.success({ content: 'PDF 导出成功！', key: 'pdf_export' });
    } catch (error) {
      console.error(error);
      message.error({ content: '导出失败，请重试', key: 'pdf_export' });
    } finally {
      setIsExporting(false);
    }
  };

  const renderWidgetContent = (widget) => {
    // 渲染纯表格或数字大字报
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

    // 构建强大且健壮的 ECharts 配置项
    const getOption = () => {
      const data = widget.data;
      if (!data || data.length === 0) return {};

      const keys = Object.keys(data[0]);
      
      // 1. 智能提取 X 轴
      const xAxisKey = keys.find(k => typeof data[0][k] === 'string' && isNaN(Number(data[0][k]))) || keys[0];

      // 2. 智能提取 Y 轴 (严格过滤掉文本列)
      let yAxisKeys = keys.filter(key => {
        if (key === xAxisKey) return false;
        const testVal = data[0][key];
        return typeof testVal === 'number' || (typeof testVal === 'string' && !isNaN(parseFloat(testVal)));
      });

      if (yAxisKeys.length === 0 && keys.length > 1) {
        yAxisKeys = [keys.find(k => k !== xAxisKey) || keys[1]];
      } else if (yAxisKeys.length === 0) {
        yAxisKeys = [keys[0]];
      }

      // 3. 强制数据清洗
      const cleanData = data.map(row => {
        const newRow = { ...row };
        yAxisKeys.forEach(k => { newRow[k] = parseFloat(newRow[k]) || 0; });
        return newRow;
      });

      const xData = cleanData.map(item => item[xAxisKey]);
      const chartType = widget.chartType || 'bar';

      // 饼图
      if (chartType === 'pie') {
        return {
          tooltip: { trigger: 'item' },
          legend: { top: '5%', left: 'center', type: 'scroll' },
          series: [{ type: 'pie', radius: '50%', data: cleanData.map(item => ({ name: item[xAxisKey], value: item[yAxisKeys[0]] })) }]
        };
      }

      const isHorizontal = chartType === 'horizontal_bar';
      const actualChartType = isHorizontal ? 'bar' : chartType;

      const seriesData = yAxisKeys.map(key => ({
        name: key,
        type: actualChartType,
        data: cleanData.map(item => item[key]),
        label: { show: isHorizontal, position: 'right' }
      }));

      // === 看板渲染条形图支持 ===
      if (isHorizontal) {
        return {
          tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
          legend: { data: yAxisKeys },
          grid: { left: '3%', right: '8%', bottom: '3%', top: '15%', containLabel: true },
          xAxis: { type: 'value' },
          yAxis: { type: 'category', data: xData, axisLabel: { interval: 0, width: 100, overflow: 'truncate' } },
          series: seriesData
        };
      }

      // 常规图表
      return {
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        legend: { data: yAxisKeys },
        grid: { bottom: '15%', containLabel: true },
        xAxis: { type: 'category', data: xData, axisLabel: { interval: 'auto', rotate: 45, overflow: 'truncate', width: 80 } },
        yAxis: { type: 'value' },
        series: seriesData
      };
    };

    return <ReactECharts key={widget.chartType} option={getOption()} style={{ height: '100%', width: '100%' }} notMerge={true} />;
  };

  return (
    <div style={{ padding: '0 10px', height: '100%', display: 'flex', flexDirection: 'column' }}>
      <Tabs
        type="editable-card"
        onChange={setActiveKey}
        activeKey={activeKey}
        onEdit={onEditTabs}
        items={dashboards.map(db => ({
          key: db.id,
          label: (
            <span contentEditable suppressContentEditableWarning onBlur={(e) => handleRenameTab(db.id, e.target.innerText)} style={{ padding: '0 4px', outline: 'none' }}>
              {db.name}
            </span>
          )
        }))}
      />

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <Space>
          <Button type="primary" icon={<AppstoreAddOutlined />} onClick={() => setIsHistoryModalVisible(true)}>
            从历史对话拉取图表
          </Button>
        </Space>
        {currentDashboard.items.length > 0 && (
          // 替换掉原生的 window.print()
          <Button icon={<PrinterOutlined />} onClick={exportToPDF} loading={isExporting}>
            导出看板报告 (PDF)
          </Button>
        )}
      </div>

      <div ref={containerRef} style={{ flex: 1, overflow: 'auto', paddingBottom: '20px' }}>
        {/* 给需要导出的核心区域套上 exportRef */}
        <div ref={exportRef} style={{ padding: '10px', background: '#f5f7fa', minHeight: '100%' }}>
          {canvasWidth === 0 ? null : (
            currentDashboard.items.length === 0 ? (
              <Empty description="当前看板空空如也，点击上方按钮从历史记录中拉取图表吧！" style={{ marginTop: 100 }} />
            ) : (
              <GridLayout
                className="layout"
                layout={currentDashboard.items.map(i => i.layout)}
                cols={12}
                rowHeight={40} 
                width={canvasWidth}
                onLayoutChange={onLayoutChange}
                draggableHandle=".drag-handle"
              >
                {currentDashboard.items.map(item => (
                  <div key={item.id} style={{ background: '#fff', borderRadius: '8px' }}>
                    <Card 
                      size="small" 
                      onDoubleClick={(e) => {
                        e.stopPropagation(); 
                        if (item.isOrphaned && onResurrectWidget) {
                          onResurrectWidget(item);
                        } else if (onJumpToChat && item.source) {
                          onJumpToChat(item.source.sessionId, item.source.msgId);
                        }
                      }}
                      title={
                        <Tooltip title={item.isOrphaned ? "双击唤醒此图表" : "双击可跳转到关联的对话记录"}>
                          <div className="drag-handle" style={{ cursor: 'move', width: '100%', display: 'flex', alignItems: 'center', gap: '8px' }}>
                            <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: item.isOrphaned ? '#888' : 'inherit' }}>
                              {item.title}
                            </span>
                            {item.isOrphaned ? <Tag color="error">源对话已删</Tag> : (item.isSynced ? <Tag color="green">实时联动</Tag> : <Tag color="default">固定快照</Tag>)}
                          </div>
                        </Tooltip>
                      }
                      extra={
                        <Space size="middle">
                          {/* 联动开关 */}
                          {item.isOrphaned ? (
                            <Tooltip title="源对话已删除。点击可「复活」此图表，进入新对话继续向 AI 追问。">
                              <Button type="text" size="small" onClick={() => onResurrectWidget(item)} className="resurrect-btn">
                                <DisconnectOutlined style={{ color: '#ff4d4f' }} />
                              </Button>
                            </Tooltip>
                          ) : (
                            <Tooltip title={item.isSynced ? "当前与源对话实时联动。点击可固定数据。" : "当前为固定快照。点击可与源对话实时联动。"}>
                              <Button type="text" size="small" onClick={() => toggleSyncStatus(item.id)}>
                                {item.isSynced ? <LinkOutlined style={{ color: '#52c41a' }} /> : <PushpinOutlined />}
                              </Button>
                            </Tooltip>
                          )}
                          
                          {/* 放大按钮（居中） */}
                          <Tooltip title="全屏查看图表">
                            <Button type="text" size="small" onClick={() => setEnlargedWidget(item)}>
                              <FullscreenOutlined />
                            </Button>
                          </Tooltip>

                          {/* 删除按钮 */}
                          <Button type="text" danger icon={<DeleteOutlined />} size="small" onClick={() => handleRemoveWidget(item.id)} />
                        </Space>
                      }
                      style={{ height: '100%', display: 'flex', flexDirection: 'column', boxShadow: '0 2px 8px rgba(0,0,0,0.08)' }}
                      bodyStyle={{ flex: 1, overflow: 'hidden', position: 'relative', padding: '12px' }}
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

      <Modal
        title={<div style={{ fontSize: '18px', fontWeight: 'bold' }}>{enlargedWidget?.title}</div>}
        open={!!enlargedWidget}
        footer={null}
        onCancel={() => setEnlargedWidget(null)}
        width="80%" // 占据屏幕 80% 的宽度
        bodyStyle={{ height: '70vh', padding: '24px', position: 'relative' }} // 占据屏幕 70% 的高度
        destroyOnClose
      >
        {enlargedWidget && renderWidgetContent(enlargedWidget)}
      </Modal>

      <Modal 
        title="📥 从历史对话拉取数据分析" 
        open={isHistoryModalVisible} 
        onCancel={() => setIsHistoryModalVisible(false)} 
        footer={null} 
        width={900}
        bodyStyle={{ display: 'flex', height: '600px', padding: 0 }}
      >
        <div style={{ width: '250px', borderRight: '1px solid #f0f0f0', overflowY: 'auto', padding: '10px 0' }}>
          <List
            size="small"
            dataSource={sessions}
            renderItem={session => (
              <List.Item 
                onClick={() => setSelectedSessionId(session.id)}
                style={{ cursor: 'pointer', padding: '12px 16px', background: selectedSessionId === session.id ? '#e6f4ff' : 'transparent', borderLeft: selectedSessionId === session.id ? '3px solid #1677ff' : '3px solid transparent' }}
              >
                <Space><MessageOutlined style={{ color: '#888' }} /> {session.title}</Space>
              </List.Item>
            )}
          />
        </div>

        <div style={{ flex: 1, overflowY: 'auto', padding: '24px', background: '#f5f7fa' }}>
          {!selectedSessionId ? (
            <Empty description="请先在左侧选择一个对话" style={{ marginTop: 150 }} />
          ) : (
            <List
              dataSource={(sessions.find(s => s.id === selectedSessionId)?.messages || []).filter(m => m.sql && m.data && m.data.length > 0)}
              locale={{ emptyText: "该对话中没有生成任何图表或数据" }}
              renderItem={msg => {
                const isText = msg.chart_suggestion === 'text_only' || msg.chart_suggestion === 'table';
                const chartTitle = getChartTitle(sessions.find(s => s.id === selectedSessionId), msg);
                
                return (
                  <Card size="small" style={{ marginBottom: 20, borderRadius: 12, boxShadow: '0 4px 12px rgba(0,0,0,0.05)' }} bodyStyle={{ padding: '16px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 16 }}>
                      <div>
                        <Tag color={isText ? 'blue' : 'green'}>{isText ? '核心数值' : '图表分析'}</Tag>
                        <strong style={{ fontSize: '15px', marginLeft: 8 }}>{chartTitle}</strong>
                        <div style={{ color: '#888', fontSize: '12px', marginTop: 8 }}>
                          SQL 概览: {msg.sql.substring(0, 60)}...
                        </div>
                      </div>
                      <Button type="primary" icon={<PlusOutlined />} onClick={() => handleAddFromHistory(msg, chartTitle)}>
                        拉取到当前看板
                      </Button>
                    </div>
                    
                    <div style={{ height: isText ? '120px' : '280px', background: '#fff', border: '1px solid #f0f0f0', borderRadius: '8px', padding: '10px', position: 'relative' }}>
                      {renderWidgetContent({ data: msg.data, chartType: msg.chart_suggestion }, true)}
                    </div>
                  </Card>
                );
              }}
            />
          )}
        </div>
      </Modal>
    </div>
  );
}