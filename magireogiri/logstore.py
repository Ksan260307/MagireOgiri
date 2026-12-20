"""ゲームのログ（お題・全員の回答・投票・得点）を 1 ゲーム 1 ファイルの JSON で残す。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
DATA_DIR_ENV = "OGIRI_DATA_DIR"


def default_data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "data"


class LogStore:
    def __init__(self, directory: Path | str | None = None):
        self.directory = Path(directory) if directory else default_data_dir() / "logs"
        self._lock = threading.Lock()

    def _path(self, game_id: str) -> Path:
        if not isinstance(game_id, str) or not ID_RE.match(game_id):
            raise ValueError("ゲームの番号が正しくありません")
        return self.directory / f"{game_id}.json"

    def save(self, log: dict) -> None:
        path = self._path(log.get("id"))
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)

    def _read(self, path: Path) -> dict | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("format") == 1 else None

    def load(self, game_id: str, *, include_playing: bool = False) -> dict | None:
        try:
            path = self._path(game_id)
        except ValueError:
            return None
        data = self._read(path)
        if data is None:
            return None
        if data.get("status") == "playing" and not include_playing:
            return None  # 遊んでいる最中のゲームは、だれが AI か分かってしまうので見せない
        return data

    def all_logs(self, *, include_playing: bool = False) -> list[dict]:
        """新しい順。"""
        if not self.directory.exists():
            return []
        logs = []
        for path in sorted(self.directory.glob("*.json"), reverse=True):
            data = self._read(path)
            if data is None:
                continue
            if data.get("status") == "playing" and not include_playing:
                continue
            logs.append(data)
        return logs

    def summaries(self) -> list[dict]:
        rows = []
        for log in self.all_logs():
            names = {p["id"]: p["name"] for p in log.get("participants", [])}
            humans = [p["name"] for p in log.get("participants", []) if p.get("kind") == "human"]
            odai_count = sum(len(r.get("odai", [])) for r in log.get("rounds", []))
            rows.append(
                {
                    "id": log["id"],
                    "status": log.get("status"),
                    "started_at": log.get("started_at"),
                    "finished_at": log.get("finished_at"),
                    "mode": log.get("mode"),
                    "players": humans,
                    "ai_count": sum(1 for p in log.get("participants", []) if p.get("kind") == "ai"),
                    "rounds": len(log.get("rounds", [])),
                    "odai_count": odai_count,
                    "winners": [names.get(w, "?") for w in log.get("winners", [])],
                }
            )
        return rows

    def delete(self, game_id: str) -> bool:
        try:
            path = self._path(game_id)
        except ValueError:
            return False
        with self._lock:
            if path.exists():
                path.unlink()
                return True
        return False

    def close_stale(self, now: float | None = None) -> int:
        """前回アプリを閉じたときに遊んでいる途中だったゲームを「中止」にして、見返せるようにする。"""
        count = 0
        for log in self.all_logs(include_playing=True):
            if log.get("status") == "playing":
                log["status"] = "aborted"
                log["finished_at"] = log.get("finished_at") or now or time.time()
                self.save(log)
                count += 1
        return count
