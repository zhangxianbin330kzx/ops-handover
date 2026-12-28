# 值班 AI 助手接入

页面右下角提供只读聊天入口。助手可分析本次交接快照，也可按问题请求单模块的最新接口数据；不修改交接、核对或原因，不执行运维操作，也不发送群消息。入口默认显示图标，鼠标悬停展开说明，点击打开聊天。

## 当前接入边界

已按用户提供的 Python 示例实现 HTTP POST、Bearer 鉴权和 `model/messages` 请求体。模型适配统一接收 Chat Completions 的 SSE 流或普通 JSON 响应；模型名沿用示例，地址和 key 保留空值，不预设接口路径，不返回模拟模型回答。接口状态中的 `configured=true` 只表示已启用适配且必填配置有效，不代表网关连接已验证。

在 `backend/site_config.py` 填写完整的模型请求 URL 和 key，然后启用：

```python
AI_ASSISTANT_ENABLED = True
AI_ASSISTANT_URL = ""       # 填完整请求 URL，不会自动追加 /v1 或 /chat/completions
AI_ASSISTANT_API_KEY = ""   # 仅在服务器本地填写
AI_ASSISTANT_MODEL = "example-model"
AI_ASSISTANT_MAX_TOKENS = 16384
AI_ASSISTANT_ENABLE_THINKING = True
AI_ASSISTANT_THINKING_STYLE = "chat_template_kwargs"
AI_ASSISTANT_STREAM = True
AI_ASSISTANT_RESPONSE_FORMAT = "prompt"
```

模型名按截图保留，可按现场服务的真实名称修改。没有新增选项的旧配置仍按原方式调用，不自动改变现场参数；不会向请求体发送未经确认的 `timeout` 字段。配置为空或无效时显示尚未接入，不发送 HTTP 请求；默认文件中的开关仍为 False。

### 不同模型的明确适配

`AI_ASSISTANT_THINKING_STYLE` 决定 `AI_ASSISTANT_ENABLE_THINKING` 的传递方式；它描述网关能力，不根据模型名称猜测：

| 值 | 请求中的字段 | 官方示例对应方式 |
| --- | --- | --- |
| `chat_template_kwargs` | `chat_template_kwargs: {enable_thinking: true/false}` | Qwen 的 vLLM/SGLang 部署示例；旧配置默认 |
| `thinking` | `thinking: {type: "enabled"/"disabled"}` | DeepSeek 官方 API |
| `enable_thinking` | `enable_thinking: true/false` | Qwen 的 Model Studio 示例 |
| `omit` | 不发送思考控制字段 | 网关不接受客户端思考参数时使用，行为由网关决定 |

参考：[Qwen3.5-35B-A3B 官方接入说明](https://huggingface.co/Qwen/Qwen3.5-35B-A3B)、[DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)。内部转发网关可能统一或限制这些参数，最终以现场接口约定为准。

`AI_ASSISTANT_RESPONSE_FORMAT = "json_object"` 会增加 `response_format: {type: "json_object"}`；只在网关确认支持时启用。`"prompt"` 沿用仅提示词约束。JSON 模式提高语法约束，但不能代替答案、工具和证据校验，也不保证事实正确。可先在现场验证关闭思考与 JSON 模式的组合；本次没有代改任何现场配置或验证内部服务。

`AI_ASSISTANT_STREAM = False` 请求普通 JSON；True 请求 SSE。适配器以实际响应的 `Content-Type` 识别两者，兼容请求流式却返回 `application/json` 的网关；`application/*+json` 也按 JSON 处理。缺少类型且请求流式时继续按原 SSE 解析。普通 JSON 只接受 `choices[0].message.content`，SSE 只拼接 `choices[0].delta.content`；不从任意包装、网页或说明文字中猜测答案。返回网页、非成功 HTTP 状态、异常结束或断流都明确报错，不自动换参数重试。

`backend/site_adapters.py` 已导入 `backend.app.assistant_gateway.answer_assistant`。旧现场升级时只合并这条导入和 AI 配置块，保留现有采集函数、配置及数据库。自定义网关仍可实现同一签名 `answer_assistant(*, system_message, context, question, history)`，其返回约定见下方。填写配置后重启实际使用的 Web 服务，在助手中重新检测；状态接口不主动调用模型，只有发送问题才验证连通性。

适配器将 `system_message` 放在 system 消息，将合法历史按原顺序传递；最后一个 user 消息是包含 `question` 和 `context` 的 JSON 引用数据。凭据仅用于 Authorization 请求头，不放入模型消息或浏览器响应；不自动重试或跟随 HTTP 重定向。

## 流式响应和完成判定

请求体的 `stream` 控制服务端生成方式，Requests 的 `stream=True` 始终用于受限读取 HTTP 响应。后端按 SSE 事件拼接 `choices[0].delta.content`，或读取普通 JSON 的 `choices[0].message.content`；独立的 `reasoning_content` 不作为答案，也不记入日志。浏览器继续在校验完成后一次显示最终答案，不直接显示未经校验的模型片段。

- SSE 必须收到 `[DONE]`，否则视为中断；普通 JSON 必须完整接收并解析。两者若返回 `finish_reason`，只接受 `stop`，`length` 等截断/非正常结束会报错。为兼容既有网关，完成但缺少 `finish_reason` 仍允许进入内容校验。
- 支持直接 JSON 和完整的 JSON 代码围栏；不从混合说明文字中猜取 JSON。空内容、无效 JSON、错误事件或错误返回结构不会再标为成功。
- 模型返回只允许 `{answer,evidence_ids}` 或 `{tool_calls}` 两种包装；答案长度、证据归属、工具名称及参数继续由后端统一校验。
- 流读取上限 8 MB，单事件 1 MB，最终 JSON 文本 100000 字符（兼容中文 JSON unicode 转义）；超限报错，不截取后冒充完整回答。成功、失败或中断均关闭响应。

## 按需只读查询

后端向模型提供一个工具 `query_latest`，唯一参数是白名单模块名。当前采用 JSON 文本协议：模型在消息 `content` 中输出下面的对象，后端解析并执行白名单查询。不向网关发送原生 `tools`，原生 `delta.tool_calls` / `message.tool_calls` 仍会拒绝并提示协议不兼容；可选的 `response_format` 仅约束内容 JSON，不改变查询协议。

```json
{"tool_calls":[{"name":"query_latest","arguments":{"module":"alerts"}}]}
```

后端查询后再次调用同一个 `answer_assistant`，`context.live_queries` 携带本次累计结果；`context.tools` 是可用工具定义，`context.query_budget` 给出剩余模块数、轮次、秒数和固定日期/方向。已查询模块直接复用，包括失败结果。模型最终返回：

```json
{"answer":"根据本次告警查询结果……","evidence_ids":["latest:alerts:1"]}
```

| module | 复用的查询入口 | 范围 |
| --- | --- | --- |
| inspection / alerts / changes / todos | 当前运行模式的 collector.collect | 巡检、告警、变更、上游待办 |
| duty | 当前运行模式的 duty_provider | 本次交接双方日期和班次的排班 |
| batch / online | collect_batch / collect_online | 批次、流量 |
| maintenance / alert_events | collect_maintenance / collect_alert_events | 维护通告、生产事件 |
| rights | collect_rights | 高权工单 |

查询条件由后端固定为当前交接记录的日期与方向。变更、高权工单仅在晚班查询，早班返回 `unavailable_scope`。用户或模型不能传入其他日期、URL、SQL、命令或函数名。维护通告与交接采集共用筛选规则：早班覆盖交接当天，晚班延伸到次日 09:00（不含），已经结束的维护排除；仍由现场适配器返回覆盖此范围的候选通告。排班可能查询交接双方的两个日期，因此一个模块查询不一定只有一次上游 HTTP 请求。

每次回答最多两轮查询、四个不同模块、三次模型调用。后端先校验整轮工具名称、参数和预算，任何非法项都会阻止该轮全部查询。查询前、模型返回后、查询返回后均检查记录版本；记录变化则结束本次回答。

模型工具调用路径不包含数据库保存、重新采集保存、交班提交、核对、消息推送或命令执行。最新查询结果只在当前问答内存中使用，不覆盖原交接快照、不推进版本、不生成业务操作记录。现场 `collect_*` 和排班适配器是受信任代码，必须保持只读，并使用仅有查询权限的账号；模型适配器只负责模型通信，不能自行执行模型要求的操作。

总问答等待上限 90 秒，浏览器 95 秒；每个 Web 进程最多两次在途问答，忙碌时返回 429。所有模型调用与查询共享本轮预算，不为每轮重新分配 90 秒。内置适配器按 `query_budget.remaining_seconds` 设置连接超时（最多 5 秒）及静默读取超时（最多 30 秒），每次接收字节也检查截止时间，连续半行/心跳不能无限延长流。没有沿用示例的 600 秒等待。

Requests 的连接/读取超时不是整个请求的墙钟上限，见 [Requests 2.19.1 超时与流式响应说明](https://github.com/psf/requests/blob/v2.19.1/docs/user/advanced.rst)。整轮 90 秒由问答外层控制；超时后不启动后续查询，也不会接收迟到回答。正在阻塞的 Python/网络调用无法由线程等待超时强制终止，槽位会保留到它真正结束，有限网络读取超时限制静默等待，见 [Python 3.7 Future 超时与取消说明](https://docs.python.org/3.7/library/concurrent.futures.html#future-objects)。现场其他上游适配函数同样需要有限超时。

在 demo 模式下只查询样例来源，明确标记 `sample`，不调用生产适配器。production 模式只使用真实适配入口；未接入、失败或无结果不会回退到样例或旧快照。

## 数据和口径

后端直接读取已保存的完整交接记录，不采用前端当前页或浏览器传来的统计。总数覆盖完整快照；分类分布最多展示 60 类，省略的类别和记录数量单列。证据最多 60 条，每段文本最多 480 字符，截断时响应的 `context.truncated=true`。输入仅投影需要的业务字段，排班不包含结构化手机号和账号，也不包含推送凭据；选定文本字段出现对象或数组时，不展开其中内容。

- 交班方、接班方是采集时的排班信息，不能据此断言此刻实际在岗。
- 负载表示事项数量、状态和系统分布，不表示人工投入时间、忙闲百分比或所需人数。
- “已核对”不表示故障已经解决。批次剩余数与异常标记分别判断。
- 未接入、没有查询结果或采集失败表示未知；不能算成零或正常。
- 异常统计以 `coverage_complete` 标识来源是否完整；来源不全时，`total/missing_reason` 为 `null`，`observed_total/observed_missing_reason` 仅表示已获取记录中的数量。
- 模型可提出可能原因和下一步检查，不能把推测写成已证实根因。
- `source=sample` 是本地样例。采集时间、交接记录和版本随回答展示。

最新查询与快照分别投影，最新结果不套用旧记录的核对状态、异常原因、人工补充或已选择交接人。每个查询最多提供15条证据、15000个JSON字符；四个模块合计最多60条证据、60000个JSON字符。超限时先裁证据并增加省略数量；统计本身仍超限时，将该统计置为 `null` 并明确说明，不能解释为零。模型看到的统计在未截断时基于该模块完整返回数据。

## HTTP 约定

`GET /api/assistant/status` 返回 `configured`、`mode=adapter`、`read_only_queries=true`、`message`；尚未配置模型时仍不能发送问题或触发查询。

### 错误层次与诊断编号

浏览器为每次请求生成 `X-OPS-Request-ID`。后端接受格式合法的编号，否则生成新编号；响应头及 JSON 错误中的 `error.request_id` 返回同一编号。接口故障及助手错误提示显示诊断编号，便于在浏览器控制台与服务器日志中关联；普通业务校验和版本冲突保留原文，控制台仍记录编号。代理直接返回网页时可能没有后端响应头，浏览器仍保留自己发送的编号；只有代理转发了该头、且请求到达 OPS，服务器才会有对应记录。缺少日志本身不能证明模型未收到请求。

| 错误码 | 层次及含义 |
| --- | --- |
| `HTTP_GATEWAY_TIMEOUT` / `HTTP_GATEWAY_ERROR` | 浏览器收到非 JSON 的 504 / 502、503；需核对入口代理和 OPS，不直接归因模型 |
| `HTTP_HTML_RESPONSE` / `HTTP_REDIRECT_RESPONSE` | 浏览器收到网页或重定向后的非 JSON，检查登录拦截、API 路由 |
| `HTTP_EMPTY_RESPONSE` / `HTTP_INVALID_JSON` / `RESPONSE_READ_ERROR` | OPS HTTP 响应为空、JSON 无法解析或读取中断；与模型内容 JSON 错误分开 |
| `NETWORK` / `TIMEOUT` | 浏览器连接失败 / 浏览器等待超时；不能仅据此确定模型超时 |
| `BACKEND_ERROR` / `ASSISTANT_UNAVAILABLE` | OPS 未处理异常 / 无法启动助手工作任务 |
| `ASSISTANT_MODEL_CONNECT_TIMEOUT` / `ASSISTANT_MODEL_READ_TIMEOUT` / `ASSISTANT_MODEL_TIMEOUT` | 连接模型超时 / 等待模型数据超时 / 模型调用耗尽剩余预算 |
| `ASSISTANT_MODEL_HTTP_ERROR` / `ASSISTANT_MODEL_NETWORK_ERROR` | 模型网关返回非成功状态 / 模型 HTTP 连接错误；日志保留 HTTP 状态，不保留响应正文 |
| `ASSISTANT_MODEL_PROTOCOL_ERROR` | 模型接口返回网页、不符合 Chat Completions 包装或返回当前未启用的原生工具调用 |
| `ASSISTANT_MODEL_FORMAT_ERROR` | 模型内容为空、不是有效 JSON，或顶层结构不符合答案/查询约定 |
| `ASSISTANT_MODEL_STREAM_INTERRUPTED` / `ASSISTANT_MODEL_TRUNCATED` | 缺少完成标记、HTTP 读取中断 / 模型返回异常结束原因；不显示部分答案 |
| `ASSISTANT_ADAPTER_ERROR` | 自定义模型适配器执行异常，需按编号查看日志；不回显异常原文 |
| `ASSISTANT_TIMEOUT` | 整轮模型及业务查询的总预算耗尽 |
| `ASSISTANT_INVALID_RESPONSE` | 最终答案内容或证据归属校验失败 |

### 脱敏阶段日志与通用边界

Python logger `ops.assistant` 输出单行 JSON 到已有日志处理器；没有处理器时使用标准错误输出。用现有后台脚本启动时，查看它重定向的 `ops.log`，按页面诊断编号检索。事件覆盖 HTTP 开始/结束、工作线程真实结束、模型轮次、响应头、首字节、首段内容/思考、完成或失败，以及业务查询开始/结束。超时后仍运行的工作线程保留相同编号，结束时才释放槽位。

只记录状态码、阶段、错误分类、异常类型名、内容类型类别、结束原因、字节/字符数、历史条数、预算和毫秒耗时。模型思考只计字符数。浏览器失败日志同样只含编号、状态、错误码、内容类型类别和耗时。不得加入密钥、Authorization/Cookie、URL、完整请求/响应、用户问题、业务正文、思考正文或异常字符串/堆栈。

通用化分两层：模型接口把已确认的传输包装转换成统一的 `{answer,evidence_ids}` / `{tool_calls}`；业务接口仍由各自的采集适配器把现场格式转换成现有标准结构，然后进入 `status/facts/evidence` 投影。成功空列表、null/无结果、未接入、失败保持不同含义。此次仅补充业务查询的脱敏阶段日志，没有放宽业务字段校验、改变维护筛选或猜测任意 `data/result/content` 的含义。

`POST /api/handovers/{id}/assistant`：

```json
{
  "expected_version": 1,
  "revision": 1,
  "question": "这次交接有哪些异常需要优先跟进？",
  "history": []
}
```

问题最多 2000 字符。历史消息只允许 `user/assistant` 完整交替，最多 6 对；每个回答最多 12000 字符，历史总长度最多 32000 字符。前端仅保留当前页面会话，不落数据库或浏览器存储。

成功响应包含 `answer`、服务端确认存在的 `evidence=[{id,module,title}]`、`context`（记录 ID、revision、version、快照采集时间、交接日期/方向、来源、截断标记）和 `queries`。每条查询回执包含模块名、`status`、`source`、`queried_at`、`scope`、`truncated`；未查询时为空列表。状态严格区分 `ok/unconfigured/no_data/error/unavailable_scope`，页面显示“本次查询”及时间、范围。`queried_at` 表示本次接口查询时间，不保证上游数据本身实时更新。模型提供的未知证据 ID 会使该次响应失败，不生成虚构链接。

请求开始及模型返回后都会校验记录版本。核对、修改、重新采集或切换记录后，旧会话清空、在途旧回答丢弃。`409 STALE_VERSION/STALE_REVISION` 需刷新交接数据；`503 ASSISTANT_UNCONFIGURED` 表示未接入；其他失败按上述错误码区分模型、适配器、OPS 和请求入口。

`502 ASSISTANT_INVALID_TOOL_REQUEST` 拒绝未允许的工具或参数；`502 ASSISTANT_QUERY_LIMIT` 表示超过查询预算；`504 ASSISTANT_TIMEOUT` 表示问答超时；`429 ASSISTANT_BUSY` 表示并发容量已满。用户问题保留供重试。聊天不会保存到数据库或浏览器存储。

组件使用 Vue 3.5.44 的文本插值渲染用户与模型内容，不使用 `v-html`；依据 [Vue 官方安全说明](https://vuejs.org/guide/best-practices/security)。新增功能沿用 Python 3.7 / Flask 1.0.2 / Requests 2.19.1 运行基线，无新增运行依赖。

验证采用本机 HTTP 模拟网关与隔离测试数据库，覆盖请求参数、SSE 完成/中断、JSON、超时、错误脱敏及查询后再次回答。真实网关地址和 key 尚未填写，因此不代表实际模型连通性或回答质量已验证。

### 2026-11-11 本地验证记录

- Python 3.14.2：后端全量 918 项通过；随后补充普通 JSON 的真实本机 HTTP 查询循环、SSE 包装错误分类，最后的网关及诊断专项 80 项通过。两种传输均验证查询后再次回答及数据库不变。
- Node 测试：前端最终全量 395 项通过，包括写操作响应读取中断后核对已保存回执、不自动重发，以及维护更新和版本冲突提示保持原文。
- 前端构建成功，输出到 `/tmp/ops-assistant-build.dCTLcf`，未覆盖运行中的 `web/dist`；仍有主包超过 500 kB 的构建提示。
- 六个改动的 Python 应用/配置文件通过 Python 3.7 语法解析。Docker daemon 未运行，本轮未执行 Python 3.7 / Flask 1.0.2 / Requests 2.19.1 运行测试；本机后端全量测试有三条 Python 3.14 多线程进程使用 fork 的弃用警告。
- 没有修改现场配置、重启服务、生成发布包或验证内部模型网关。维护筛选另行复核 52 项通过，相关实现与 11 月 10 日升级包内文件一致。
