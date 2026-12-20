"""部屋（GameRoom）をスレッドから安全に動かし、Claude への依頼・時間切れ・ログ保存をまとめる。"""

from __future__ import annotations

import random
import threading
import time
from typing import Callable

from .ai import AiError, fallback_answers, pick_builtin_odai
from .game import GameError, GameRoom, Participant
from .logstore import LogStore
from .style import StyleProfile, build_profile

MAX_NOTICES = 5


class Controller:
    def __init__(self, room: GameRoom, backend, store: LogStore, *, tick_seconds: float = 0.5, retries: int = 1):
        self.room = room
        self.backend = backend
        self.store = store
        self.retries = retries
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.notices: list[dict] = []  # 親画面に出すお知らせ
        self.ai_busy = 0
        self._profile: StyleProfile | None = None
        self._stop = threading.Event()
        self._ticker = threading.Thread(target=self._tick_loop, args=(tick_seconds,), daemon=True)
        self._ticker.start()

    # ------------------------------------------------------------------ 共通

    def stop(self) -> None:
        self._stop.set()

    def _notice(self, text: str, level: str = "warn") -> None:
        self.notices.append({"text": text, "level": level, "at": time.time()})
        del self.notices[:-MAX_NOTICES]
        self.room.version += 1

    def _after(self) -> None:
        """状態を変えたあとに必ず呼ぶ（lock の中で）。"""
        request = self.room.take_ai_request()
        if request:
            self._spawn(self._answer_worker, request)
        if self.room.log_dirty and self.room.game_id:
            self.room.log_dirty = False
            try:
                self.store.save(self.room.to_log())
            except OSError as err:
                self._notice(f"ログを保存できませんでした（{err}）")
            self._profile = None  # ゲームが終わった瞬間から学習に入るように
        self.changed.notify_all()

    def _spawn(self, target: Callable, *args) -> None:
        threading.Thread(target=target, args=args, daemon=True).start()

    def act(self, fn: Callable, *args):
        with self.lock:
            try:
                return fn(*args)
            finally:
                self._after()

    def wait(self, known_version: int, timeout: float) -> int:
        with self.changed:
            self.changed.wait_for(lambda: self.room.version != known_version or self._stop.is_set(), timeout=timeout)
            return self.room.version

    def _tick_loop(self, seconds: float) -> None:
        while not self._stop.wait(seconds):
            with self.lock:
                if self.room.tick():
                    self._after()

    # ------------------------------------------------------------------ 学習

    def profile(self, refresh: bool = False) -> StyleProfile:
        if self._profile is None or refresh:
            self._profile = build_profile(self.store.all_logs())
        return self._profile

    def learning_summary(self) -> dict:
        return self.profile().summary()

    # ------------------------------------------------------------------ 操作

    def view(self, viewer: Participant | None, host: bool) -> dict:
        with self.lock:
            data = self.room.view(viewer, host=host)
            data["ai_busy"] = self.ai_busy > 0 and self.room.phase == "preparing"
            if host:
                data["notices"] = list(self.notices)
            return data

    def start(self) -> None:
        with self.lock:
            count = self.room.start()
            settings = self.room.active_settings
            avoid = [o["text"] for log in self.store.all_logs()[:10] for r in log.get("rounds", []) for o in r.get("odai", [])]
            self._profile = None  # 前のゲームの結果も学習に入れ直す
            self._spawn(self._odai_worker, self.room.game_id, count, settings.theme, avoid, settings.model)
            self._after()

    def abort(self) -> None:
        with self.lock:
            log = self.room.abort()
            try:
                self.store.save(log)
            except OSError as err:
                self._notice(f"ログを保存できませんでした（{err}）")
            self._profile = None
            self._after()

    def back_to_lobby(self) -> None:
        with self.lock:
            self.room.back_to_lobby()
            self._profile = None
            self._after()

    # ------------------------------------------------------------------ Claude への依頼

    def _with_retry(self, fn: Callable, *args):
        last: AiError | None = None
        for _ in range(self.retries + 1):
            try:
                return fn(*args)
            except AiError as err:
                last = err
        raise last  # type: ignore[misc]

    def _odai_worker(self, game_id: str, count: int, theme: str, avoid: list[str], model: str) -> None:
        with self.lock:
            self.ai_busy += 1
        try:
            try:
                texts = self._with_retry(self.backend.generate_odai, count, theme, avoid, model)
                source = "claude"
                problem = None
            except AiError as err:
                texts = pick_builtin_odai(count, avoid, random.Random())
                source = "builtin"
                problem = f"Claude にお題を頼めなかったため、用意してあるお題を使います（{err}）"
            with self.lock:
                if self.room.game_id != game_id:
                    return
                if problem:
                    self._notice(problem)
                try:
                    self.room.provide_odai(texts, source)
                except ValueError:
                    self.room.provide_odai(pick_builtin_odai(count, avoid, random.Random()), "builtin")
                self._after()
        finally:
            with self.lock:
                self.ai_busy -= 1

    def _answer_worker(self, request: dict) -> None:
        with self.lock:
            self.ai_busy += 1
            settings = self.room.active_settings
            guidance_profile = self.profile() if settings.learn else StyleProfile()
            model = settings.model
        try:
            personas = [persona for _, persona in request["ais"]]
            guidance = guidance_profile.guidance(request["context"])
            note = ""
            try:
                answers = self._with_retry(self.backend.generate_answers, request["odai"], personas, guidance, model)
            except AiError as err:
                answers = fallback_answers(len(personas), random.Random())
                note = "fallback"
                with self.lock:
                    self._notice(f"Claude に AI の回答を頼めなかったため、予備の回答を使いました（{err}）")
            mapping = {pid: text for (pid, _), text in zip(request["ais"], answers)}
            with self.lock:
                if self.room.game_id == request["game_id"]:
                    self.room.provide_ai_answers(request["round"], request["index"], mapping, note)
                self._after()
        finally:
            with self.lock:
                self.ai_busy -= 1


__all__ = ["Controller", "GameError"]
