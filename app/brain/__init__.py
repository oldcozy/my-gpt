"""두뇌 연결. 설정(MYGPT_BRAIN)에 따라 고른다."""

from __future__ import annotations

from app.config import Settings


def make_brain(settings: Settings):
    if settings.brain == "app-server":
        from app.brain.app_server import AppServerBrain

        return AppServerBrain(settings)
    if settings.brain == "exec":
        from app.brain.exec_cli import ExecBrain

        return ExecBrain(settings)
    raise ValueError(f"모르는 두뇌 연결 방식이에요: {settings.brain}")
