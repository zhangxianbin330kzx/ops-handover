"""Gunicorn / 现场 WSGI 服务入口；启动时初始化当前运行模式的数据库。"""
from .app.main import create_app

app = create_app()
