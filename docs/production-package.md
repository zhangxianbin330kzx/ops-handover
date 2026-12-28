# OPS 生产运行包 · Python 3.7 · 2026-11-23

本包提供生产后端、已构建的前端页面、启动脚本和环境说明。目标为 Linux / Python 3.7.0 / Flask 1.0.2 / Requests 2.19.1 / Gunicorn 20.0.4，Python 链接的 SQLite 必须 ≥3.24.0。运行不需要 Node.js，不安装或升级现场依赖。

包中不含测试用例、测试夹具、演示数据、前端开发源码、开发依赖、虚拟环境、日志或业务数据库。`site_config.py`、`site_adapters.py` 从空白模板生成，生产模式默认启用，AI 地址、key、业务地址及群配置留空。未接入来源保持待核实，不返回演示结果。

## 升级与保留

1. 先校验随包 SHA-256，解压后在根目录执行 `sha256sum -c MANIFEST.sha256`。合入现场配置前执行全量校验。
2. 等待在途推送结束，停止原 Web、提醒和采集进程；备份旧代码、现场配置、自有脚本和数据库。SQLite 使用备份接口或停服一致性备份，不要只复制仍在运行的主文件而遗漏 WAL。
3. 将新版解压到独立目录，带回现场已有 `backend/site_config.py`、`backend/site_adapters.py` 及其引用的自有脚本。保留原环境变量和原 `OPS_DB_PATH` 绝对路径；若旧版使用默认库，先定位原库并显式设置其原绝对路径。不能用包内空白配置覆盖现场接入代码。
4. 后端 `backend/app/`、后台 worker、`scripts/` 和整个 `web/dist/` 成套更新，不能混用新旧版本。Nginx 独立托管时同步它实际读取的静态目录。

**首次升级只启动 Web，先核对保留设置，再启动完整后台。** 保留清理默认启用，保留最近 14 天（含今天），采集后台首次运行可能永久删除既有超期记录及其快照、回执，回收站也适用。若尚未确定保留要求，先在「平台设置 → 记录保留周期」关闭自动清理。关闭自动采集不会关闭清理。

## Python 环境与启动

在新版根目录，用现场原 Python 3.7 解释器；下方两个路径是占位示例，执行前必须替换为现场已核实的实际路径：

```sh
export OPS_PYTHON=/现场原环境/bin/python3
export OPS_DB_PATH=/现场原数据库绝对路径/ops.sqlite3
export OPS_MODE=production
"$OPS_PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 7), sys.version; print(sys.version)'
"$OPS_PYTHON" scripts/check-environment.py
```

FAIL 必须处理，WARN 需核实。保留原 Requests 2.19.1 / idna 3.3 声明范围警告，检查不会升级依赖。详见 [环境说明](docs/environment.md)。

首次升级只启动 Web，查看历史记录并保存保留设置：

```sh
"$OPS_PYTHON" -m gunicorn.app.wsgiapp --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 180 backend.wsgi:app
```

通过既有平台代理访问页面，确认设置后停止上述临时 Web。随后沿用原服务管理方式执行 `bash scripts/start-production.sh`；若原来手动后台运行，则执行：

```sh
bash scripts/start-background.sh
```

后台入口需要 Linux 已有 `flock`、`curl`、`nohup`，管理 Web、提醒及采集三个进程；日志在 `$HOME/ops-logs/ops.log`，启动器 PID 在 `$HOME/ops-logs/ops.pid`。停止前核对 PID 属于本项目，再向启动器发送 TERM。启动健康检查失败不代表后台已经退出，先检查日志与 PID，避免重复启动。不要与既有进程管理程序重复启动。

## 11 月 23 日更新

- 业务必采来源失败时，交班人可为每个失败来源填写进展。排班不可用时仍阻止交班。接班人需要逐项知悉采集异常，才能完成接班。
- 核对操作与当前模块标题对齐。进入核对、确认、推送等主要操作使用红色，补齐异常说明后显示「已填写 · 修改」。
- 图片简报在对应模块卡片显示待核实状态。文字通知列出采集异常和人工说明。未确认提醒从第二次起按设置同时 @ 接班人与固定联系人，正文省去单独列联系人的一行。

### 可选的告警和生产事件采集模板

本次发布的 `optional/site_collectors/` 内有 `alt_sso_login.py`、`query_alerts.py` 和 `query_event.py`。三份文件放在同一个目录使用。需要接入时，将其复制到现场后端的独立模块目录，按现场配置填写 SSO 请求、目标地址和两组原始 JQL。在已有 `backend/site_adapters.py` 内将 `collect_alerts(day, handover)` 和 `collect_alert_events(day, handover)` 分别接到对应模板的同名函数。启动器不会加载可选目录。

首次接入时分别核对 SSO 代理首跳返回的 TGC、两组分页、事件编号和时间字段。对照现场已知班次分别查询有记录和无记录的情况，再验证认证或分组查询失败时平台显示采集异常。模板在日志中给出出错步骤。现场账号、查询条件和凭据仅在部署环境填写。

## 既有功能与升级注意事项

- 页头值班日历、值班签到、帮助指南、问题反馈统一为图标入口，鼠标悬停或键盘聚焦显示名称气泡；未配置入口显示「暂未开放」。
- 手动新增待办保留稳定标识，保存响应丢失后核实保存结果；重试不重复新增。未保存草稿有关闭和离开保护，保存错误与版本冲突在弹窗内显示并保留输入。
- 自动采集、未确认提醒、自动清理的状态明确区分任务在线、未收到运行状态、运行状态更新超时和功能已关闭；没有状态记录不表述为服务未启动。
- 维护通告修正晚班跨日范围：晚班覆盖交接当天至次日 09:00（不含），早班保持当天范围；均筛除已结束记录。采集、交班前复核与助手查询采用相同口径。
- 助手包含请求诊断编号和脱敏阶段日志，支持按已确认的网关能力配置思考参数、普通 JSON 或 SSE 响应。

维护跨日修复的接入要求：现场 `collect_maintenance(day, handover)` 接口参数不变，但晚班查询需覆盖至次日 09:00，并包含与窗口重叠的跨日维护；若现场脚本只查询当天，需同步扩大其查询范围。包内仅有适配模板，不能用它覆盖现场查询代码。已保存的旧快照不会自动补入此前过滤掉的次日通告，重新采集后才采用新结果；重新采集会按原有规则重置异常原因与核对状态，应先核对并保留人工记录。已发起推送及历史快照保留当时内容。

继续保留全站默认 110% 显示，以及本次交接、历史记录、平台设置、接班核对的统一导航、蓝灰配色和内容宽度。本包沿用既有依赖基线，不安装或升级依赖。

更新完整 `web/dist/` 后，浏览器恢复 **100%** 缩放并强制刷新；页面自身提供 110% 显示，若浏览器仍设为 110%，会叠加放大。网页不会改写浏览器菜单中的缩放值。切换以上页面时检查导航尺寸、颜色和位置保持一致，再检查弹窗关闭、助手拖动和流量展开/收起。

交接事项按维护通告、生产事件、当前待办、变更交接排列。图片简报的流量监控沿用页面表格，全部系统展开；页面仍默认显示四行并支持滚动、展开。批次、巡检和告警摘要整行可打开详情，助手保留旋转和交互反馈并减少常驻动画。

「平台设置 → 未确认提醒」新增固定联系人姓名和手机号。首次交班通知不计入自动提醒次数，第 1 次自动提醒仅 @ 接班人，第 2 次及以后同时 @ 接班人和固定联系人，同手机号去重。联系人留空时仍只提醒接班人。只修改联系人不重置计时和次数，从下一条待发送提醒生效；已认领的发送任务保留原联系人。确认接班后停止，发送结果未知时仍暂停。自动提醒同步采用新版日期班次、人员和提醒次数格式。

数据库初始化会增量添加 `reminder_settings.escalation_contact`，原配置、历史和提醒计数保留，新字段默认空。升级后核实提醒进程心跳、联系人及手机号，并使用已授权测试群验证第 1 次、第 2 次提醒和确认后停止；页面显示已配置不代表真实 @ 已送达。

## 页头跳转入口

将需要的字段合入现场 `backend/site_config.py`，填写真实的完整 HTTP(S) 页面地址后重启 Web；留空时入口显示「暂未开放」，旧配置缺少新增字段也可正常启动：

```python
DUTY_CALENDAR_URL = ""
DUTY_SIGNIN_URL = ""
HELP_URL = ""
FEEDBACK_URL = ""
```

日历页面地址 `DUTY_CALENDAR_URL` 与排班查询接口 `DUTY_URL` 分开配置。点击已配置入口会在新标签页打开。此生产包不包含本地预览使用的模拟跳转页面或地址。

## AI 接入

现场 `backend/site_adapters.py` 合入 `from .app.assistant_gateway import answer_assistant`；旧文件若已有同名占位函数，应替换该定义，保留其他现场采集函数。将下面字段合入现场 `backend/site_config.py`：

```python
AI_ASSISTANT_ENABLED = False
AI_ASSISTANT_URL = ""
AI_ASSISTANT_API_KEY = ""
AI_ASSISTANT_MODEL = "example-model"
AI_ASSISTANT_MAX_TOKENS = 16384
AI_ASSISTANT_ENABLE_THINKING = True
AI_ASSISTANT_THINKING_STYLE = "chat_template_kwargs"
AI_ASSISTANT_STREAM = True
AI_ASSISTANT_RESPONSE_FORMAT = "prompt"
```

填写完整请求地址和 key 后启用并重启 Web；地址不会自动追加路径，模型名按现场实际服务核对。凭据只在服务端。助手仅执行白名单只读查询，不覆盖交接快照、不发送群消息；配置状态不等于模型连通性验证。

新增配置缺省保持原请求方式。`AI_ASSISTANT_THINKING_STYLE` 可选 `chat_template_kwargs`、`thinking`、`enable_thinking` 或 `omit`；仅按现场网关实际支持的协议选择。`AI_ASSISTANT_STREAM=False` 请求普通 JSON，`AI_ASSISTANT_RESPONSE_FORMAT="json_object"` 仅在网关确认支持时启用，不根据模型名称自动切换。失败时使用页面诊断编号关联现有 `ops.log` 中的脱敏阶段记录；不会将本地模型试验视为内部网关验证。

## 验收与回退

检查 `/api/health` 的 `status=ok`、`runtime_mode=production`、`frontend_ready=true`、`test_tools_enabled=false`；确认原历史与回执保留、提醒和采集心跳正常、保留设置正确，并验证实际接口与授权测试群回执。健康接口不证明业务接口、模型或群消息送达。

回退须先停新版全部服务，成套恢复旧代码、静态资源和原启动配置。仅退代码不会恢复已永久删除的记录；恢复数据库前先备份新版当前库并核对新增交接及发送回执，不能让旧主库混用新版残留 WAL/SHM。
