export class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export const apiUrl = path => 'api' + path;

const validRequestId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(value);

export function diagnosticMessage(error, message = error.message) {
  const suffix = validRequestId(error.requestId) ? '（诊断编号：' + error.requestId + '）' : '';
  return suffix && !message.endsWith(suffix) ? message + suffix : message;
}

function invalidResponse(response, text, mime) {
  const status = response.status, label = '（HTTP ' + status + '）';
  if (status === 504) return new ApiError('网关等待上游超时' + label + '，未收到 OPS 的 JSON 结果；需核对代理和后端耗时', status, 'HTTP_GATEWAY_TIMEOUT');
  if ([502,503].includes(status)) return new ApiError('网关或后端链路异常' + label + '，返回内容不是 OPS 的 JSON 结果', status, 'HTTP_GATEWAY_ERROR');
  if ([401,403].includes(status)) return new ApiError('请求被拒绝' + label + '，请检查登录状态或访问权限', status, 'HTTP_ACCESS_DENIED');
  if (status >= 500) return new ApiError('后端或代理返回异常响应' + label + '，请按诊断编号查看日志', status, 'HTTP_SERVER_ERROR');
  if (response.redirected) return new ApiError('接口请求被重定向并返回非 JSON 内容' + label + '，请检查登录跳转及访问入口', status, 'HTTP_REDIRECT_RESPONSE');
  if (!text.trim()) return new ApiError('OPS 接口返回空响应' + label + '，未收到可用结果', status, 'HTTP_EMPTY_RESPONSE');
  if (mime === 'text/html' || text.trimStart().startsWith('<')) return new ApiError('接口返回了网页而非 JSON' + label + '，请检查登录页面拦截或 API 路由', status, 'HTTP_HTML_RESPONSE');
  return new ApiError('OPS 接口响应不是有效 JSON，或内容不完整' + label + '，请按诊断编号核对响应链路', status, 'HTTP_INVALID_JSON');
}

export async function request(path, {method = 'GET', body, timeout = 30000} = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  const started = performance.now();
  let requestId = globalThis.crypto?.randomUUID?.() || Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
  let received = false, businessError = false, status = 0, mime = 'unknown';
  try {
    const response = await fetch(apiUrl(path), {
      method, cache: 'no-store', signal: controller.signal,
      headers: {'X-OPS-Request-ID':requestId, ...(body === undefined ? {} : {'Content-Type': 'application/json'})},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    received = true; status = response.status;
    const responseId = response.headers?.get('X-OPS-Request-ID');
    if (validRequestId(responseId)) requestId = responseId;
    const contentType = response.headers?.get('Content-Type')?.split(';',1)[0].trim().toLowerCase() || '';
    if (['application/json','text/event-stream','text/html','text/plain'].includes(contentType)) mime = contentType;
    else if (contentType.startsWith('application/') && contentType.endsWith('+json')) mime = 'application/json';
    const text = await response.text();
    let data;
    try { data = JSON.parse(text); }
    catch (error) {
      if (error.name !== 'SyntaxError') throw error;
      throw invalidResponse(response, text, mime);
    }
    if (!response.ok) {
      if (validRequestId(data?.error?.request_id)) requestId = data.error.request_id;
      const detail = Array.isArray(data?.detail) ? data.detail.map(item => item?.msg).filter(item=>typeof item==='string').join('；') : data?.detail;
      const message = typeof data?.error?.message === 'string' ? data.error.message : typeof detail === 'string' ? detail : '请求失败（HTTP ' + status + '）';
      const code = typeof data?.error?.code === 'string' ? data.error.code : 'HTTP_ERROR';
      businessError = status >= 400 && status < 500 && !code.startsWith('ASSISTANT_');
      throw new ApiError(message, status, code);
    }
    return data;
  } catch (error) {
    let failure;
    if (error.name === 'AbortError') failure = new ApiError('浏览器等待接口响应超时，结果未确认；请先查看已保存状态', 0, 'TIMEOUT');
    else if (error instanceof ApiError) failure = error;
    else if (received) failure = new ApiError('接口响应读取中断，未收到完整结果，请检查请求链路', status, 'RESPONSE_READ_ERROR');
    else failure = new ApiError('浏览器连接 OPS 接口失败，请检查网络及访问入口', 0, 'NETWORK');
    failure.requestId = requestId;
    failure.elapsedMs = Math.round(performance.now() - started);
    if (!businessError) failure.message = diagnosticMessage(failure);
    // Metadata only: never log URL, request/response bodies, headers or exception text.
    console.warn('OPS request failed', {request_id:requestId, code:failure.code, http_status:status,
      content_type:mime, elapsed_ms:failure.elapsedMs});
    throw failure;
  } finally { clearTimeout(timer); }
}
