# 现场接口适配

将已有代码放入 `backend/` 下的 Python 模块，由 `backend/site_adapters.py` 导入并调用。使用普通同步函数；核心来源可能并行查询。导入模块时不执行查询、登录或推送。所有网络调用要设置超时、检查业务成功，并在适配层取出完整业务数据，不把第一页当成全量。

业务函数的 `day` 为 Python `datetime.date`，`handover` 为 `morning` 或 `evening`。早上对应前一晚到当天早上，晚上对应当天白班；筛选字段按真实接口契约映射。

| 函数 | 返回结构 |
|---|---|
| `collect_inspection(day, handover)` | 列表；记录表示异常，成功 `[]` 表示未发现异常 |
| `collect_alerts(day, handover)` | 告警列表，保留关闭、未知等原状态 |
| `collect_changes(day, handover)` | 五组列表对象或成功 `[]`，仅晚上采集 |
| `collect_todos(day, handover)` | 待办事项列表 |
| `get_tgc()` | 有效 TGC 字符串 |
| `get_duty(day)` | `day_shift` 和 `night_shift` 两个列表 |
| `collect_online(day, handover)` | 现场交易流量字典，见下方 |
| `collect_batch(day, handover)` | 批次行列表，见下方；旧摘要对象仍兼容 |
| `verify_robot_response(response)` | `sent`、`rejected` 或 `unknown` |
| `answer_assistant(*, system_message, context, question, history)` | 内置 HTTP/SSE 适配，填写 AI 配置后使用；返回协议见 [AI 助手接入](ai-assistant.md) |

核心查询成功无记录返回 `[]`；查询尚无结果返回 `None` 或抛 `IntegrationNoData`；未接入保留 `IntegrationNotConfigured`；失败抛 `IntegrationUnavailable` 或异常。异常类来自 `backend.app.errors`。不能用 `except: return []` 将失败写成正常。

以下只是字段形状示例，不能作为生产数据。真实内容应按现场查询替换：

```json
{
  "inspection": [{"system":"实际系统","rule_name":"实际规则","check_time":"实际检查时间","check_result":"实际异常说明"}],
  "alerts": [{"alertKey":"实际告警编号","sproject":"实际系统","status":"实际状态","level":"实际级别","createTime":"实际发生时间","summary":"实际说明"}],
  "changes": {"preAuditList":[],"todoCountList":[],"doingList":[],"finishedList":[],"elseList":[]},
  "todos": [{"jira_key":"实际事项编号","handover_content":"实际交接内容","assignee":"实际经办人","handover_by":"实际交接人","handover_time":"实际交接时间"}]
}
```

每个函数只返回对应部分，不能返回上面的整个包装对象。变更行使用 `orderId/system/orderStatus/beater/executer`；`beater` 为提单人。

排班人员保留 `teamName/userName/userAccount/mobilePhone`，手机号为字符串。在 `backend/site_config.py` 设置 `DUTY_A_POST`、`DUTY_DISPATCH_POST`，与现场 `teamName` 的实际值一致，不能直接套用通用示例文本。`get_duty` 可直接复用已有查询，也可通过 `get_tgc` 复用项目的日期转换；早上会分别查询前一天和当天。排班 URL 在 `site_config.py` 中填写；未配置时不得回退为样例。

```json
{"day_shift":[],"night_shift":[]}
```

`collect_online(day, handover)` 直接返回现场查询脚本取得的系统字典。外层键为系统编码，`system_name` 为系统名称，`autoSwitch` 为自动切换开关。每个机房用自己的名称作键，值为该机房的当前流量百分比。可解析的同结构合成样例见 [online-traffic.json](examples/online-traffic.json)。

```json
{
  "APP1": {"system_name": "示例交易系统", "autoSwitch": true, "ROOM-A": "64.5", "ROOM-C": "35.5"},
  "APP2": {"system_name": "示例支付系统", "autoSwitch": false}
}
```

比例支持 0 到 100 的数值和十进制数字字符串，`"64.5"` 显示为 64.5%。系统可以返回任意机房名，多个系统的机房也可以不同。缺少机房字段时仍显示系统和开关，机房值为 `null` 时该机房占比显示未提供。开关使用布尔值，未知为 `null`。旧 `east`/`west` 列表和历史采集记录仍可读取。

`collect_batch` 直接返回已有查询处理好的批次行列表。以下为泛化示例，不能作为生产数据；完整可解析样例见 [batch-monitoring.json](examples/batch-monitoring.json)：

```json
[{"system":"ORDER","region":"ROOM_A","is_abnormal":true,"job_remains":116,"ignore_detail":"","abnormal_detail":"对账任务执行失败\n下游等待重试"}]
```

前五个字段必填，`abnormal_detail` 为可选字段。

| 字段 | 类型与含义 |
|---|---|
| `system` | 系统名称或编码，非空字符串，去除首尾空白后最多 100 字符 |
| `region` | 所属机房名称或编码，非空字符串，去除首尾空白后最多 100 字符 |
| `is_abnormal` | 布尔值，`true` 表示异常，`false` 表示无异常；不接受字符串或数字，也不为缺失字段补 `false` |
| `job_remains` | 剩余未完成批次，非负整数，**已经扣除被忽略的批次**，平台不再次扣减 |
| `ignore_detail` | 被忽略批次的说明文本，空字符串表示无；保留全文、空格与换行，不解析或猜测忽略批次数 |
| `abnormal_detail` | 接口提供的异常描述，类型同 `ignore_detail`。省略或传空字符串表示没有描述，传 `null` 或其他非字符串值会判为结构错误。明细兼容 `失败:批次A 批次B 逾期未开始:批次C 逾期未结束:批次D`，按状态分组显示名称；原文仍可查看。异常状态取自 `is_abnormal`，交班人另填「异常原因」。 |

一“组”是一个 `(system, region)` 组合，同一系统可以有多个机房；相同组合重复返回时整次结果判为结构错误，避免重复计数。最多接收 200 组，`job_remains` 单项及合计均不得超过 `9007199254740991`，防止浏览器整数精度丢失。

`job_remains == 0` 显示已完成，大于 0 显示未完成；异常情况仅依据 `is_abnormal`，不由剩余数量或忽略明细推断。可同时存在“已完成但有异常”或“无异常但未完成”。汇总中的“含忽略明细 N 组”只统计去除空白后仍有文本的组数，不表示忽略了 N 个批次。不推测接口未提供的总批次或完成率，也不将剩余批次当作失败数量。

批次详情中的失败、逾期未开始、逾期未结束数量，仅统计 `abnormal_detail` 已提供且可识别的名单；批次名按空白分隔，同一系统机房、同一类型去重，不推断接口没有返回的批次。半角、全角冒号均兼容，未知描述保留原文；`is_abnormal=true` 但缺少可识别明细时显示待核实。上游查询若包含 `job_status=3`，应同步返回该分支的异常描述；只有布尔异常值无法推导具体失败名称。忽略项和未完成数量仍独立展示。

无数据返回 `None` 或 `[]`，显示待核实，不等于全部完成；没有接口保留 `IntegrationNotConfigured`。缺必填字段、类型不符、负数、重复组合或不安全整数显示获取失败，不能回退到演示数据。`ignore_detail` 和 `abnormal_detail` 均按纯文本显示。

旧 `{ "summary": "实际摘要", "details": ["实际说明"] }` 格式继续兼容。已保存快照及已创建通知任务不改写；新采集才保存新列表。生产适配入口仍默认未接入，需调用现场已有查询函数返回真实结果，不能把样例接作生产来源。

机器人需填写地址、实际群号。`verify_robot_response` 已按 2026-10-30 提供的图片、文字推送成功回执实现，`ROBOT_RESPONSE_VERIFIER_CONFIGURED=True` 已开启这套判定。可解析样例见 [robot-send-success.json](examples/robot-send-success.json)：

```json
{"data": null, "retCode": "0000", "retMsg": "success"}
```

- HTTP 2xx 且 `retCode` 严格等于字符串 `"0000"` 时返回 `sent`；`data: null` 表示没有附加数据，不作为失败依据。`retMsg` 作为回执说明，不靠单独的 `success` 文案判定成功。
- 非 2xx、非 JSON、缺少返回码、数字 `0` 或其他未核实返回码均返回 `unknown`。当前只有成功样例，未推测任何明确拒绝发送的返回码；确认网关失败契约后，才能把确定未发出的拒绝映射为 `rejected`。
- 成功回执额外保存 `gateway_response.http_status`、`retCode`（最多 64 字符）、`retMsg`（最多 200 字符），不保存原始 `data`。`receipt_id` 仍是本地流水号，截图中没有网关消息 ID；网关返回成功不代表接收人已经阅读。
- 超时或结果未知时保留原任务和内容，不自动重发；已有未知任务不会因为本次代码更新自动改成成功。应先核实该任务实际发送结果。

现场已有采集代码时，只更新 `site_adapters.py` 的 `verify_robot_response` 函数，并将 `site_config.py` 中的 `ROBOT_RESPONSE_VERIFIER_CONFIGURED` 设为 `True`；保留其他已接入函数和现场配置。成功回执证据由 `backend/app/integrations/messaging.py` 保存，可同步该文件（如有现场定制，合并对应变更）。重启实际运行的服务后生效。

截图里的测试函数只执行 `print(resp)`，调用方会拿到 `None`；复用该测试函数时需显式 `return resp`。本项目由 `WeComMessenger` 直接发送并读取响应，再交给上述判定函数，不需要重复调用截图中的发送方法。

也可通过 `OPS_TGC_PROVIDER` 和 `OPS_ROBOT_RESPONSE_VERIFIER` 指定可导入的 `模块名:函数名`；自定义响应判定优先于默认判定，需同步确认其规则。页面保存的群号优先于配置默认值；任务重试沿用创建时群号。不要记录凭据、Cookie 或登录响应。

## 维护通告与生产事件

在现场的 `backend/site_adapters.py` 中对接这两个函数。参数 `day` 是交接日期（Python `date`），`handover` 为 `morning` 或 `evening`。脚本返回 `list[dict]`，平台保留结果的返回顺序及相同事件编号的独立记录。维护通告另外按交接日期和当前检查时刻筛选；生产事件沿用查询脚本的结果范围。

| 函数 | 标题及主要字段 |
| --- | --- |
| `collect_maintenance(day, handover)` | 标题 `informTitle`，窗口 `startTime`、`endTime`，影响 `areaContent`，正文 `informContent`。详情展示源记录提供的通告人、值班信息、联系方、备注及状态码。 |
| `collect_alert_events(day, handover)` | 直接返回现场查询函数已筛选的列表。文字通知和图片简报展示事件单号 `jiraKey`、发生时间 `startTime`、事件类型 `level`、系统 `sprojectKey` 和状态 `status`。描述 `description` 仅在事件详情中展示。 |

维护通告的 `startTime`、`endTime` 请提供完整日期与时分（可含秒），如 `2026-11-09 11:00:00` 或 `2026-11-09T11:00:00+08:00`。无时区时按北京时间解释，显式时区先换算为北京时间。有效窗口采用 `[startTime, endTime)`：早班需与交接当天 `[00:00, 次日00:00)` 重叠，晚班需与 `[当天00:00, 次日09:00)` 重叠；两者都要求 `endTime` 晚于本次检查时刻。结束时刻到达即排除。晚班纳入次日凌晨才开始的维护，次日 09:00 才开始的维护不纳入；09:00 前已开始但持续到 09:00 之后的维护仍保留。只给日期、只给时分、缺失或非法时间、结束不晚于开始的记录无法可靠判定，原样保留供核实，不将其误报为无维护。

`collect_maintenance(day, handover)` 的参数不变。现场查询必须返回与上述范围重叠的候选通告，或更宽的完整候选列表，再由平台筛选；不要先限定「开始日期等于 day」或在晚班只查当天。平台不会凭空补齐上游未返回的次日记录。已保存的旧快照不会自动增加此前被过滤的通告，需要重新采集才会补入；重新采集沿用原有流程，会重置异常原因和核对状态，操作前应先核对并保留人工记录。

平台在采集和进入交班预览时检查上述条件；从预览到确认发送之间若有通告结束，会保存筛选后的新版本并要求重新核对预览，本次不发送。筛选只改变维护模块，其他采集数据及已填原因保留。同一版本始终使用同一份维护数据，详情、摘要和自动图文一致；历史版本、已经建立的本轮推送任务保持原内容。人工编辑的通知正文保留在新版本中，需要由值班人同步核对。

新格式要求 `jiraKey` 为非空字符串。详情还可展示 `ip/microservice`、`summary` 和 `eventSource`。推送中缺失的可选字段显示“未提供”，保留每条记录及其原始顺序。

旧格式仍支持标题 `eventContent`、记录时间 `createTime`、类别 `eventLevel`、说明 `eventRectification`、编号 `eventId`。旧格式短标题最多 32 个字符，切换消息在明确的 `>happen_time(…)` 参数段之前截断。成功无记录返回 `[]`，没有查询结果返回 `None`，尚未接入可抛 `IntegrationNotConfigured`。保留 v3 现场适配文件且尚未添加新函数时，相应模块显示未接入。

每个新采集的快照分别保存两份结果。图片简报每类最多展示 2 条，自动交班文字每类最多展示 3 条，详情保留全部记录。两个模块各确认一次，成功空列表需确认无记录，来源不可用时确认已知悉并保留待核实状态。升级前的快照沿用当时已采集的模块，下一次重新采集才启用新增核对项。

### 晚班高权工单

在现场的 `backend/site_adapters.py` 里实现 `collect_rights(day, handover)`，直接调用你已有的查询函数并返回结果。平台仅在白班交晚班时调用，`day` 是所选交接日期（Python `date`），`handover` 为 `evening`。现场函数需要 `YYYY-MM-DD` 格式的变更日期时，传入 `day.isoformat()`。

现场函数可以返回截图中的完整响应字典，也可以返回已确认查询成功的 `data` 字典。收到完整响应时，平台校验业务 `code` 为整数 0 后读取 `data`。

- `db_rightsApply_orders` 是数据库权限申请工单号列表，保留接口顺序，支持按工单号搜索、分页、逐项核对和按所选工单或本页批量核对。工单号内的日期不参与筛选。
- `sys_rightApply_orderCount` 是按系统返回的权限申请工单数。涉及系统数按数量大于零的系统统计。此字段与数据库工单清单分别展示。
- 清单为空时仍展示系统统计。尚未接入、查询失败或字段无效时提示待核实，接班人可单独确认已知悉该状态。旧快照按原采集内容回看。
