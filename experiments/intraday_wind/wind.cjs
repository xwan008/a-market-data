// Standalone research client, Node 22+. No repository or account data is sent.
'use strict';
const endpoint = 'https://mcp.windalice.com/vserver_wind_tools/mcp/';
const query = '仅查 Wind 自有 A 股行情，贵州茅台 600519.SH。返回最近一个已收盘交易日的交易日、未复权收盘价（元）、成交额（元）、原始行情时间和时区。另列最新成交价、当日累计成交额、原始报价时间和时区、交易状态及延迟标志。区分日线和盘中，缺失用 null，不使用查询时间替代，不搜索网页。请返回结构化字段。';

async function message(response, id) {
  const result = obj => {
    if (obj?.id !== id || obj.jsonrpc !== '2.0') return;
    if (obj.error || !obj.result) throw Error('RPC_ERROR');
    return obj.result;
  };
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    const value = result(await response.json());
    if (!value) throw Error('UNMATCHED_REPLY');
    return value;
  }
  const decoder = new TextDecoder();
  let buf = '';
  for await (const chunk of response.body) {
    buf += decoder.decode(chunk, { stream: true });
    const frames = buf.split(/\r?\n\r?\n/);
    buf = frames.pop();
    for (const frame of frames) {
      const data = frame.split(/\r?\n/).filter(l => l.startsWith('data:'))
        .map(l => l.slice(5).trimStart()).join('\n');
      if (!data) continue;
      const value = result(JSON.parse(data));
      if (value) return value;
    }
  }
  throw Error('UNMATCHED_REPLY');
}

async function probe(token, selection, send = fetch) {
  if (!token || /\s/.test(token)) throw Error('TOKEN_REQUIRED');
  const headers = { Authorization: 'Bearer ' + token, Accept: 'application/json, text/event-stream',
    'Content-Type': 'application/json' };
  let id = 0;
  async function rpc(method, params, notify = false) {
    const request = { jsonrpc: '2.0', method, params };
    if (!notify) request.id = ++id;
    const response = await send(endpoint, { method: 'POST', redirect: 'error',
      signal: AbortSignal.timeout(15000), headers: { ...headers }, body: JSON.stringify(request) });
    if (!response.ok) throw Error('HTTP_' + response.status);
    if (method === 'initialize') {
      const session = response.headers.get('mcp-session-id');
      if (session) headers['Mcp-Session-Id'] = session;
    }
    if (notify) { await response.body?.cancel(); return; }
    return message(response, id);
  }

  const info = await rpc('initialize', { protocolVersion: '2025-06-18',
    clientInfo: { name: 'intraday-research', version: '1' }, capabilities: {} });
  if (!info.capabilities?.tools || !info.protocolVersion) throw Error('TOOLS_UNAVAILABLE');
  headers['MCP-Protocol-Version'] = info.protocolVersion;
  await rpc('notifications/initialized', {}, true);
  const tools = [];
  let cursor;
  for (let i = 0; i < 10; i++) {
    const page = await rpc('tools/list', cursor ? { cursor } : {});
    tools.push(...page.tools);
    cursor = page.nextCursor;
    if (!cursor) break;
  }
  if (cursor) throw Error('INCOMPLETE_LIST');
  if (!selection) return tools.map(t => ({ name: t.name, readOnly: t.annotations?.readOnlyHint === true,
    fields: Object.keys(t.inputSchema?.properties || {}), required: t.inputSchema?.required || [] }));

  const [name, field] = selection;
  const matches = tools.filter(t => t.name === name);
  const t = matches[0], schema = t?.inputSchema;
  if (matches.length !== 1 || t.annotations?.readOnlyHint !== true ||
      t.annotations?.destructiveHint === true || schema?.properties?.[field]?.type !== 'string' ||
      (schema.required || []).some(k => k !== field)) throw Error('REVIEW_TOOL_SCHEMA');
  const start = performance.now();
  const answer = await rpc('tools/call', { name, arguments: { [field]: query } });
  if (answer.isError) throw Error('TOOL_ERROR');
  // Only display the raw response interactively. Never infer provider time from transport time.
  return { call_ms: Math.round(performance.now() - start), received_at: new Date().toISOString(),
    data: answer.structuredContent ?? answer.content?.filter(x => x.type === 'text').map(x => x.text) };
}

module.exports = { probe, message };
if (require.main === module) {
  const args = process.argv.slice(2);
  if (args.length && (args.length !== 3 || args[0] !== '--quote' || process.env.CI || !process.stdout.isTTY)) {
    console.error('Usage: node wind.cjs [--quote READ_ONLY_TOOL QUESTION_FIELD] (interactive only)');
    process.exitCode = 2;
  } else {
    const token = process.env.WIND_MCP_TOKEN;
    probe(token, args.length ? args.slice(1) : null).then(value => {
      const output = JSON.stringify(value, null, 2);
      console.log(output.replaceAll(token, '[redacted]').replace(/ak_[\w.~+/=-]+/g, '[redacted]'));
    }).catch(err => {
      const code = String(err.message);
      console.error(/^(HTTP_\d{3}|RPC_ERROR|UNMATCHED_REPLY|TOKEN_REQUIRED|TOOLS_UNAVAILABLE|INCOMPLETE_LIST|REVIEW_TOOL_SCHEMA|TOOL_ERROR)$/.test(code) ? code : 'TRANSPORT_OR_FORMAT_ERROR');
      process.exitCode = 1;
    });
  }
}
