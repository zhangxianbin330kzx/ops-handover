# Linux 接入

先运行 `python3 scripts/check-environment.py`，核实解释器、依赖和 SQLite。该命令不安装软件、不启动监听、不调用现场接口。配置真实适配代码与服务账号可写的 `OPS_DB_PATH` 后，再启动服务。

生产入口是 `backend.wsgi:app`，脚本使用已有 Gunicorn 20.0.4：

```sh
python3 -m gunicorn.app.wsgiapp --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 180 backend.wsgi:app
```

在项目根目录运行，或由既有进程管理配置将工作目录设为项目根目录。Gunicorn 20.0.4 使用上述可执行模块入口，也可由同一环境的 `gunicorn` 命令启动；该版本不能使用 `python -m gunicorn`。[Gunicorn 20.0.4 入口](https://github.com/benoitc/gunicorn/blob/20.0.4/gunicorn/app/wsgiapp.py)

上述命令只启动 Web 服务。未确认提醒和自动采集还需用同一环境、工作目录和 `OPS_DB_PATH` 分别启动 `python3 -m backend.reminder_worker` 与 `python3 -m backend.collection_worker`。使用 `bash scripts/start-production.sh` 会同时管理这三个进程；任一退出时启动器停止其余进程并返回失败，由现场既有进程管理程序统一重启。具体行为见 [未确认提醒](reminders.md) 与 [后台自动采集](auto-collection.md)。

采集后台还独立执行[记录保留清理](record-retention.md)，默认永久删除交接日期超过最近 14 天的记录及关联数据（含回收站）。首次启动新版后台前核对保留设置和现场备份要求；关闭自动采集不会关闭保留清理。保留规则和后台状态均在「平台设置」查看。

`--threads 4` 在默认同步类型下使用 Gunicorn 的线程 worker；`--timeout 180` 是 worker 静默超时，不是所有 HTTP 请求的强制截止时间，现场采集代码仍须设置请求超时。这是单机启动配置，未据此承诺容量或高可用。[Gunicorn 20.0.4 参数](https://github.com/benoitc/gunicorn/blob/20.0.4/gunicorn/config.py)

`python3 -m backend.app.main` 和 `scripts/start-local.sh` 使用 Flask 开发服务器，仅用于临时联调。生产使用 Gunicorn 或现场既有 WSGI 服务导入同一应用。[Flask 1.0.2 部署说明](https://github.com/pallets/flask/blob/1.0.2/docs/deploying/index.rst)

## 手动后台启动

Linux 现场已有 `flock`、`curl`、`nohup` 时，可用交付包中的后台入口。先配置生产模式、真实适配器和独立数据库路径，再由运行服务的同一账号在项目根目录执行：

```sh
export OPS_DB_PATH=/var/lib/ops-handover/ops.sqlite3
bash scripts/start-background.sh
```

示例数据库路径按现场修改。需要指定解释器时，使用 `OPS_PYTHON=/实际路径/python3 bash scripts/start-background.sh`。脚本继承当前环境，调用 `start-production.sh` 同时管理 Web、提醒和自动采集进程，仍只监听 `127.0.0.1:8000`；它不安装依赖或注册开机启动服务。

- 日志：`$HOME/ops-logs/ops.log`，追加写入，包含 Web 访问日志及服务输出。
- PID：`$HOME/ops-logs/ops.pid`，记录管理三个服务的启动器 PID。停服时先核实该 PID 仍属于本项目，再向启动器发送 `SIGTERM`；启动器会停止 Web、提醒和自动采集进程。
- 运行锁：`$HOME/ops-logs/ops.start.lock`。同一账号重复启动时会提示已有启动器；进程退出后锁自动释放，空锁文件可以保留。

启动器提前退出时，脚本返回失败并删除 PID 文件。健康检查超时则返回失败，但启动器仍可能在运行，PID 文件会保留；先检查日志及 `http://127.0.0.1:8000/api/health`，不要把脚本的失败退出直接视为服务已停止。健康检查通过只表示本地服务可响应，不证明真实接口或企微送达。脚本不负责持续重启，长期运行仍按现场服务管理规范接管，避免与已有管理程序重复启动。

## 既有平台子路径

页面、静态资源和 API 使用相对同源地址。若从 `/ops/` 接入，反代去掉该前缀，后端接收 `/api/...` 或静态路径。以下片段加入现场现有 HTTPS 与登录策略所在的 server，并按实际端口调整；它不包含登录实现：

```nginx
location = /ops {
    return 301 /ops/;
}
location /ops/ {
    proxy_pass http://127.0.0.1:8000/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 16m;
    proxy_read_timeout 180s;
}
```

页面和 `/ops/api/` 都须经过既有平台的访问校验；不按交接人额外限制操作。应用只公开 `web/dist/`，不能把整个项目作为静态根目录。

## 持久化与验收

- 使用独立生产数据库，不能上传本机演示库或手改模式标识。数据库目录应独立于代码发布目录；备份使用 SQLite 备份机制或停服一致性备份。
- 请求 `/ops/api/health`，确认生产模式及前端构建就绪。健康接口不证明上游已接通。
- 完成适配后对已有当天记录点击重新采集，刷新页面不会自动替换旧快照。
- 现场核对成功记录、成功空列表、无结果、失败及跨日排班；缺源不得显示正常。
- 只在授权测试群验证图片、文字、退回、重提和闭环。未知回执先核实，不自动重发。
- 重启后验证记录、配置和回执保留，并检查提醒进程状态、到期提醒及确认后的停止行为；最后接入现有服务管理及备份流程。

Python、服务管理、Nginx 与实际接口的目标环境结果以现场验收为准。交付检查或开发容器结果不能替代它们。
