# 环境基线与检查

以下来自提供的环境截图和环境说明，不代表已在目标服务器运行过本版本：

| 组件 | 现场版本 |
|---|---|
| Python | 3.7.0 |
| Flask / Gunicorn | 1.0.2 / 20.0.4 |
| Werkzeug / Jinja2 / MarkupSafe | 0.14.1 / 2.10 / 1.0 |
| itsdangerous / click | 0.24 / 6.7 |
| Requests / urllib3 | 2.19.1 / 1.22 |
| chardet / certifi / idna | 3.0.4 / 2021.10.8 / 3.3 |
| setuptools / pytest | 40.2.0 / 3.8.0 |

本项目需要 SQLite ≥3.24.0。实际版本取决于该 Python 解释器链接的 SQLite，不能只看系统 `sqlite3` 命令版本。`scripts/check-environment.py` 会创建内存表并执行一次 `ON CONFLICT ... DO UPDATE`，不写业务库。

Requests 2.19.1 的官方依赖声明为 `idna>=2.5,<2.8`，现场 idna 3.3 超出范围。检查脚本保留此警告并检查实际导入；导入成功不能证明真实 HTTP/TLS/域名路径均兼容。脚本不会调整现场包，真实接口连接仍须按现场环境验证。[Requests 2.19.1 依赖声明](https://github.com/psf/requests/blob/v2.19.1/setup.py)

`backend/requirements.txt` 记录直接运行依赖基线，不是要求在既有服务器执行安装或升级。Flask 的 Werkzeug、Jinja2、itsdangerous、click 等依赖也要能导入；检查脚本同时检查 MarkupSafe 和 Requests 的间接依赖。`backend/requirements-dev.txt` 仅供独立开发验证环境，pytest 7.4.4 不用于替换现场 pytest 3.8.0。[Flask 1.0.2 依赖声明](https://github.com/pallets/flask/blob/1.0.2/setup.py)

检查输出不打印凭证或第三方异常正文。后端主模块导入期间若尝试连接数据库或网络，检查会阻止并报错；不要在现场适配模块顶层执行查询、登录或推送。`backend.wsgi` 会调用应用工厂初始化数据库，属于正式启动行为，因此不在无副作用检查中导入。
