# OPS 值班交接平台

V5.3 · Vue 3 / Flask / SQLite

面向早晚班的交接工作台。交班人核实采集结果、补充异常原因并预览简报，接班人逐模块核对、批注、确认或退回。内置合成数据与模拟推送，可在本地完整演练交接。

## 工作台

- 按早晚班显示交接人员、采集时间和跨班变化。必填事项与风险提醒分开呈现。
- 查看交易流量、批次、巡检及告警，支持三机房分流和单模块重试。
- 按核心系统、重点机构和执行状态跟踪变更与发布。未完成变更可直接下钻。
- 使用事项台账、告警屏蔽、运维看板和历史记录跟进跨班问题。
- 导出图片简报、文字通知和口播摘要。外部 AI 助手默认关闭。

## Windows 快速启动

使用 Python 3.10 和 Node.js 24，在 PowerShell 中执行以下命令。配置模板首次复制后可以按需编辑。

```powershell
git clone https://github.com/zhangxianbin330kzx/ops-handover.git
Set-Location ops-handover
foreach ($name in 'site_config','site_adapters') {
  if (!(Test-Path "backend/$name.py")) { Copy-Item "backend/$name.example.py" "backend/$name.py" }
}
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements-win.txt
Push-Location web
npm ci
npm run build
Pop-Location
& '.\启动本地V5.3交接平台.ps1'
```

访问 [本地工作台](http://127.0.0.1:8053/)。启动脚本仅监听本机，使用独立数据库 `.runtime/v53-demo.sqlite3`，不会发送真实企业微信消息。后续启动只需运行最后一条命令。

## 开发与验证

```powershell
$env:PYTHONUTF8='1'
.\.venv\Scripts\python.exe -m pytest backend/tests -q
Set-Location web
npm test
npm run dev
```

开发服务器使用端口 5189，API 代理到 8053。需同时运行本地后端。

## 公开版本范围

本项目提供应用源码、通用接口模板、合成样例和自动化测试。真实环境配置、现场采集脚本、密钥、业务库、依赖和构建目录未纳入仓库。生产接入需要自行配置授权数据源及通知服务。

[仓库数据说明](docs/repository-data.md) · [接口适配](docs/adapters.md) · [历史部署参考](README-legacy.md)

交接流程设计参考 [Google SRE 事件管理](https://sre.google/sre-book/managing-incidents/)，状态提示参考 [WCAG 颜色使用说明](https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html)。
