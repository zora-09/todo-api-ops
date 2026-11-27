import os

from prometheus_client import Counter, Histogram, Info

APP_VERSION = os.getenv("APP_VERSION", "unknown")

# HTTP 请求计数：按方法 / 路由模板 / 状态码
REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)

# HTTP 请求耗时直方图
REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

# 应用版本信息（app_build_info{version="..."} 1）
VERSION_INFO = Info("app_build", "Application build information")
VERSION_INFO.info({"app": "todo-api", "version": APP_VERSION})
