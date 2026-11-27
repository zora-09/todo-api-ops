from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """配置一律来自环境变量，禁止硬编码。

    DATABASE_URL: 未设置时启动即失败（fail-fast）。
    APP_VERSION: 镜像/发布版本号，由 CI 或 compose 注入。
    """

    database_url: str
    app_version: str = "unknown"


settings = Settings()
