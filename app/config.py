"""설정. 환경 변수(.env)에서 읽는다. 비밀값은 여기에 적지 않는다."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    """.env를 읽어 환경 변수로 넣는다. 이미 있는 값은 바꾸지 않는다."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    codex_bin: str
    codex_home: Path
    codex_extra_config: tuple[str, ...]
    brain: str
    model: str | None
    effort: str | None
    cookie_secure: bool
    web_search: bool

    @property
    def db_path(self) -> Path:
        return self.data_dir / "mygpt.db"

    @property
    def workdir(self) -> Path:
        """코덱스 작업 폴더. 늘 비어 있어야 한다."""
        return self.data_dir / "workdir"


@lru_cache
def get_settings() -> Settings:
    _load_env_file(ROOT / ".env")
    env = os.environ.get
    data_dir = Path(env("MYGPT_DATA_DIR") or "./data")
    if not data_dir.is_absolute():
        data_dir = (ROOT / data_dir).resolve()
    codex_home = Path(env("MYGPT_CODEX_HOME") or data_dir / "codex-home")
    extra = tuple(part.strip() for part in (env("MYGPT_CODEX_EXTRA_CONFIG") or "").split(";") if part.strip())
    return Settings(
        host=env("MYGPT_HOST") or "127.0.0.1",
        port=int(env("MYGPT_PORT") or 8200),
        data_dir=data_dir,
        codex_bin=env("MYGPT_CODEX_BIN") or "codex",
        codex_home=codex_home.resolve(),
        codex_extra_config=extra,
        brain=env("MYGPT_BRAIN") or "app-server",
        model=env("MYGPT_MODEL") or None,
        effort=env("MYGPT_EFFORT") or None,
        cookie_secure=(env("MYGPT_COOKIE_SECURE") or "0") == "1",
        web_search=(env("MYGPT_WEB_SEARCH") or "1") == "1",
    )
