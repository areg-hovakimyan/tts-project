from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://tts:tts@postgres:5432/tts"
    SYNC_DATABASE_URL: str = "postgresql+psycopg2://tts:tts@postgres:5432/tts"
    REDIS_URL: str = "redis://redis:6379/0"
    WEBHOOK_SECRET: str = "change-me-to-a-secure-random-string"
    API_AUDIO_DIR: str = "/data/audio"
    LOG_LEVEL: str = "INFO"

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
