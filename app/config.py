from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    env: str
    origin_secret: str
    ip_hash_secret: str
    data_dir: Path
    fixtures_dir: Path
    demo_mode: bool
    database_url: str | None = None
    firestore_project: str | None = None
    base_dir: Path = BASE_DIR

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.sqlite3"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.db_path}"

    @property
    def is_local(self) -> bool:
        return self.env == "local"

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.getenv("ENV", "production").strip().lower()
        local = env == "local"
        data_dir = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()
        fixtures_dir = Path(os.getenv("FIXTURES_DIR", BASE_DIR / "fixtures")).resolve()
        origin_secret = os.getenv("ORIGIN_SECRET", "").strip()
        ip_hash_secret = os.getenv("IP_HASH_SECRET", "").strip()

        if local:
            origin_secret = origin_secret or "dev-local-secret-change-me"
            ip_hash_secret = ip_hash_secret or "dev-ip-hash-secret-change-me"

        demo_mode = os.getenv("DEMO_MODE", "1" if local else "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        return cls(
            env=env,
            origin_secret=origin_secret,
            ip_hash_secret=ip_hash_secret,
            data_dir=data_dir,
            fixtures_dir=fixtures_dir,
            demo_mode=demo_mode,
            database_url=os.getenv("DATABASE_URL") or None,
            firestore_project=os.getenv("FIRESTORE_PROJECT") or None,
        )
