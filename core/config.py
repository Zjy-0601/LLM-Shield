from typing import List


class Settings:
    APP_NAME: str = "LLM-Shield"
    VERSION: str = "0.1.0"
    CORS_ORIGINS: List[str] = ["*"]
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    USE_FAKE_REDIS: bool = False


settings = Settings()
