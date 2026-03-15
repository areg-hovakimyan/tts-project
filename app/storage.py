import os
from typing import Protocol


class StorageBackend(Protocol):
    def save(self, job_id: str, audio_bytes: bytes) -> str: ...
    def get_path(self, job_id: str) -> str: ...


class LocalStorage:
    def __init__(self, base_dir: str) -> None:
        self.base_dir = base_dir
        os.makedirs(base_dir, exist_ok=True)

    def save(self, job_id: str, audio_bytes: bytes) -> str:
        path = self.get_path(job_id)
        with open(path, "wb") as f:
            f.write(audio_bytes)
        return path

    def get_path(self, job_id: str) -> str:
        return os.path.join(self.base_dir, f"{job_id}.wav")


def get_storage() -> LocalStorage:
    from app.config import settings
    return LocalStorage(settings.API_AUDIO_DIR)
