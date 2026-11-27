# 固定版本基础镜像，禁止 latest
FROM python:3.12.7-slim-bookworm

# pip 源可用 build-arg 覆盖（国内服务器构建时走镜像加速）
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 非 root 运行
RUN groupadd --system app && useradd --system --gid app --home-dir /app app

COPY requirements.txt .
RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} -r requirements.txt

COPY app/ ./app/

USER app

# 只暴露应用端口
EXPOSE 8000

# exec 形式：uvicorn 作为 PID 1 直接接收 SIGTERM，实现优雅关闭
ENTRYPOINT ["uvicorn", "app.main:app", \
            "--host", "0.0.0.0", "--port", "8000", \
            "--timeout-graceful-shutdown", "20", \
            "--no-server-header"]
