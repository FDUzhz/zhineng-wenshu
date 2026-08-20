/** Shared parser and v2-to-UI compatibility adapter for SSE streams. */

export const parseSseBlocks = (buffer) => {
  const blocks = buffer.split('\n\n');
  const remainder = blocks.pop() || '';
  const events = blocks.flatMap((block) => {
    const lines = block.split('\n');
    const id = lines.find((line) => line.startsWith('id:'))?.slice(3).trim();
    const eventName = lines.find((line) => line.startsWith('event:'))?.slice(6).trim();
    const dataLines = lines
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart());
    if (!dataLines.length) return [];
    try {
      return [{ ...JSON.parse(dataLines.join('\n')), __sse: { id, event: eventName } }];
    } catch { return []; }
  });
  return { events, remainder };
};

export async function* readSseEvents(reader) {
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSseBlocks(buffer);
    buffer = parsed.remainder;
    yield* parsed.events;
  }
  if (buffer.trim()) {
    const parsed = parseSseBlocks(`${buffer}\n\n`);
    yield* parsed.events;
  }
}

/**
 * Convert the normalized v2 envelope into the existing UI event shape.
 * This keeps presentation migration incremental while all transports already
 * share one wire protocol.
 */
export const toUiStreamEvent = (raw) => {
  if (!raw || raw.schema_version !== 2) return raw;
  const payload = raw.data || {};
  if (raw.kind === 'stage') return {
    type: 'task', stage: payload.id, status: payload.status,
    msg: payload.message, detail: payload.detail || {}, seq: raw.seq
  };
  if (raw.kind === 'resource') return {
    type: payload.legacy_type || 'resource', data: payload.payload || {}, seq: raw.seq
  };
  if (raw.kind === 'activity') return {
    type: payload.legacy_type || 'activity', data: payload.payload || payload,
    msg: payload.message, seq: raw.seq
  };
  if (raw.kind === 'delta') return {
    type: payload.channel === 'report' ? 'report_delta' : 'delta',
    data: payload, seq: raw.seq
  };
  if (raw.kind === 'terminal') {
    return payload.status === 'completed'
      ? { type: 'done', data: payload.result || {}, seq: raw.seq }
      : {
        type: 'error', msg: payload.message || '执行失败',
        message: payload.message || '执行失败', seq: raw.seq
      };
  }
  return { type: raw.kind, data: payload, seq: raw.seq };
};

/** Pure state reducer for resources incrementally delivered by an answer run. */
export const reduceAnalysisResource = (analysis, event) => {
  const payload = event.data || {};
  if (event.type === 'analysis_plan') {
    const steps = payload.steps || payload.logic_plan?.steps || [];
    return { analysis: { ...analysis, analysisPlan: { ...payload, steps } }, payload };
  }
  if (event.type === 'sources_discovered') {
    return {
      analysis: {
        ...analysis,
        runId: payload.run_id || analysis.runId,
        sources: payload.sources || []
      },
      payload
    };
  }
  if (event.type === 'source_preview_ready') {
    const sources = (analysis.sources || []).map(source => source.id === payload.source_id
      ? {
        ...source,
        preview_status: payload.preview_status,
        preview_artifact: payload.artifact || (payload.preview ? { preview: payload.preview } : null)
      }
      : source);
    return { analysis: { ...analysis, sources }, payload };
  }
  if (event.type === 'sources_verified') {
    const sourceIdentity = source => source.id || source.source_key || source.display_name;
    const currentSources = analysis.sources || [];
    const previous = Object.fromEntries(currentSources.map(source => [sourceIdentity(source), source]));
    const verified = Object.fromEntries((payload.sources || []).map(source => [sourceIdentity(source), source]));
    const sources = [
      ...currentSources.map(source => verified[sourceIdentity(source)]
        ? { ...source, ...verified[sourceIdentity(source)], preview_artifact: source.preview_artifact || null }
        : { ...source, status: 'not_used' }),
      ...(payload.sources || []).filter(source => !previous[sourceIdentity(source)])
        .map(source => ({ ...source, preview_artifact: null }))
    ];
    return { analysis: { ...analysis, sources }, payload };
  }
  if (event.type === 'subtask_result') {
    const resource = {
      ...payload,
      data: payload.data || payload.data_preview || [],
      artifact_id: payload.artifact_id || payload.artifact_ref?.id,
      artifact_data_state: payload.artifact_ref ? 'preview' : 'inline'
    };
    return {
      analysis: { ...analysis, subtasks: { ...(analysis.subtasks || {}), [payload.id]: resource } },
      payload,
      resource
    };
  }
  if (event.type === 'data_ready') {
    const resource = {
      ...payload,
      data: payload.data || payload.data_preview || payload.artifact_ref?.preview || [],
      artifact_data_state: payload.artifact_ref ? 'preview' : 'inline'
    };
    return { analysis: { ...analysis, dataReady: resource }, payload, resource };
  }
  if (event.type === 'analysis_decision') {
    return { analysis: { ...analysis, adaptiveDecision: payload }, payload };
  }
  if (event.type === 'adaptive_result') {
    const resource = {
      ...payload,
      data: payload.data || payload.data_preview || payload.artifact_ref?.preview || [],
      artifact_data_state: payload.artifact_ref ? 'preview' : 'inline'
    };
    const adaptiveResults = [
      ...(analysis.adaptiveResults || []).filter(item => item.id !== payload.id), resource
    ];
    return { analysis: { ...analysis, adaptiveResults }, payload, resource };
  }
  return { analysis, payload };
};
