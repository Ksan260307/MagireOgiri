"""ゲームの進行と得点。

ネットワークや Claude には触れない部分だけをここに置く（時計と乱数は差し替えられる）。

流れ:
    lobby → preparing（お題づくり）→ answering（回答）→ reveal（回答発表）
          → … お題の数だけくり返す … → voting（投票）→ round_result（ラウンド結果）
          → … ラウンドの数だけくり返す … → final（最終結果）

- 人間が 2 人のとき: AI を settings.ai_count 人入れて「もう一人の人間はだれ？」
- 人間が 3 人以上のとき: AI を 1 人入れて「AI はだれ？」
- ラウンドごとに全員（AI も）に動物の仮名を配り直すので、前のラウンドの答え合わせが次に持ち越されない。
- 得点: 正しく当てた人に 3 点、他の人から票を入れられた人間には 1 票につき 1 点。
"""

from __future__ import annotations

import random
import re
import secrets
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Callable

MIN_HUMANS = 2
MAX_HUMANS = 10
MAX_NAME_LENGTH = 12
MAX_ANSWER_LENGTH = 60
POINTS_CORRECT = 3
POINTS_PER_VOTE = 1

MODE_FIND_AI = "find_ai"
MODE_FIND_HUMAN = "find_human"
MODE_LABELS = {MODE_FIND_AI: "AI はだれだ？", MODE_FIND_HUMAN: "人間はだれだ？"}
VOTE_QUESTIONS = {
    MODE_FIND_AI: "AI だと思う人に投票してください",
    MODE_FIND_HUMAN: "もう一人の人間だと思う人に投票してください",
}

PHASE_LOBBY = "lobby"
PHASE_PREPARING = "preparing"
PHASE_ANSWERING = "answering"
PHASE_REVEAL = "reveal"
PHASE_VOTING = "voting"
PHASE_ROUND_RESULT = "round_result"
PHASE_FINAL = "final"

# ラウンドごとの仮名（人間 10 人 + AI 1 人、または 人間 2 人 + AI 5 人まで足りる数）
ALIASES = [
    ("🐱", "ねこ"),
    ("🐶", "いぬ"),
    ("🐼", "パンダ"),
    ("🦊", "きつね"),
    ("🐸", "かえる"),
    ("🐧", "ペンギン"),
    ("🐻", "くま"),
    ("🐰", "うさぎ"),
    ("🐯", "とら"),
    ("🐵", "さる"),
    ("🐨", "コアラ"),
    ("🐷", "ぶた"),
]

# 人間 2 人のときに入る AI の人柄（全員が同じ調子にならないように）
# 「20代の大学生。ノリが軽く勢いで答える」は、回答が寒くわざとらしくなるのでやめた（2026-12）
AI_PERSONAS = [
    "40代の会社員。ちょっとおやじギャグ寄りで、身近なあるあるを言う",
    "30代。短く鋭い一言が好きで、言い切る",
    "高校生。くだけた話し言葉で、少し雑に打つ",
    "50代。素朴でほのぼのした答えをする",
    "20代の社会人。皮肉っぽく、斜めから答える",
]
AI_PERSONA_BLEND = "この場の参加者の平均的な一人。回答の長さ・口調・ノリは、ほかの参加者に合わせる"

SETTING_LIMITS = {
    "rounds": (1, 10),
    "odai_per_round": (1, 5),
    "answer_seconds": (0, 600),
    "ai_count": (1, 5),
}
MODELS = ("sonnet", "haiku", "opus")
MAX_THEME_LENGTH = 40


class GameError(Exception):
    """プレイヤーの操作が今の状態では受け付けられないとき（画面にそのまま出す文）。"""


def clean_text(text: object, limit: int) -> str:
    """改行や制御文字を除き、前後の空白をそろえて limit 文字までにする。"""
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFC", text)
    text = "".join(" " if ch in "\r\n\t" else ch for ch in text if ch in "\r\n\t" or unicodedata.category(ch)[0] != "C")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


@dataclass
class Settings:
    rounds: int = 3
    odai_per_round: int = 2
    answer_seconds: int = 90  # 0 は時間制限なし
    ai_count: int = 2  # 人間が 2 人のときに入る AI の数
    model: str = "sonnet"
    learn: bool = True  # 過去の回答ログから傾向を学ぶ
    theme: str = ""

    def update(self, data: dict) -> None:
        for key, (low, high) in SETTING_LIMITS.items():
            if key not in data:
                continue
            try:
                value = int(data[key])
            except (TypeError, ValueError):
                raise GameError("設定の数字が正しくありません") from None
            value = max(low, min(high, value))
            if key == "answer_seconds" and 0 < value < 20:
                value = 20
            setattr(self, key, value)
        if "model" in data:
            if data["model"] not in MODELS:
                raise GameError("Claude のモデルは sonnet / haiku / opus から選んでください")
            self.model = data["model"]
        if "learn" in data:
            self.learn = bool(data["learn"])
        if "theme" in data:
            self.theme = clean_text(data["theme"], MAX_THEME_LENGTH)


@dataclass
class Participant:
    id: str
    name: str
    kind: str  # "human" / "ai"
    token: str = ""
    persona: str = ""
    joined_at: float = 0.0
    last_seen: float = 0.0

    @property
    def is_ai(self) -> bool:
        return self.kind == "ai"


@dataclass
class Answer:
    text: str
    submitted_at: float
    timed_out: bool = False


@dataclass
class OdaiState:
    text: str
    started_at: float
    deadline: float | None
    answers: dict[str, Answer] = field(default_factory=dict)
    ai_ready: bool = False
    ai_note: str = ""
    ai_show_at: dict[str, float] = field(default_factory=dict)  # AI が「回答済み」に見え始める時刻
    force_close: bool = False
    closed: bool = False
    order: list[str] = field(default_factory=list)  # 発表の並び（参加者 id）


@dataclass
class RoundState:
    number: int
    aliases: dict[str, int]  # 参加者 id → ALIASES の番号
    odai: list[OdaiState] = field(default_factory=list)
    votes: dict[str, str] = field(default_factory=dict)  # 投票した人 → 投票先
    points: dict[str, int] | None = None
    correct: dict[str, bool] = field(default_factory=dict)


class GameRoom:
    """1 つの部屋。スレッドの排他は呼ぶ側（Controller）が行う。"""

    def __init__(self, rng: random.Random | None = None, clock: Callable[[], float] = time.time):
        self.rng = rng or random.Random()
        self.clock = clock
        self.settings = Settings()
        self.participants: list[Participant] = []
        self.version = 0
        self.log_dirty = False
        self._reset_game()

    # ------------------------------------------------------------------ 基本

    def _reset_game(self) -> None:
        self.phase = PHASE_LOBBY
        self.game_id: str | None = None
        self.mode: str | None = None
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.status = "lobby"
        self.odai_pool: list[str] = []
        self.odai_source = ""
        self.rounds: list[RoundState] = []
        self.scores: dict[str, int] = {}
        self.ai_request: dict | None = None
        self.game_settings: Settings | None = None

    def _bump(self, log: bool = False) -> None:
        self.version += 1
        if log:
            self.log_dirty = True

    @property
    def humans(self) -> list[Participant]:
        return [p for p in self.participants if not p.is_ai]

    @property
    def ais(self) -> list[Participant]:
        return [p for p in self.participants if p.is_ai]

    def get(self, pid: str) -> Participant | None:
        return next((p for p in self.participants if p.id == pid), None)

    def by_token(self, token: str | None) -> Participant | None:
        if not token:
            return None
        for p in self.humans:
            if secrets.compare_digest(p.token, token):
                return p
        return None

    @property
    def leader(self) -> Participant | None:
        humans = self.humans
        return humans[0] if humans else None

    @property
    def current_round(self) -> RoundState | None:
        return self.rounds[-1] if self.rounds else None

    @property
    def current_odai(self) -> OdaiState | None:
        rnd = self.current_round
        return rnd.odai[-1] if rnd and rnd.odai else None

    @property
    def active_settings(self) -> Settings:
        return self.game_settings or self.settings

    def planned_mode(self) -> str:
        return MODE_FIND_HUMAN if len(self.humans) == 2 else MODE_FIND_AI

    def planned_ai_count(self) -> int:
        return self.settings.ai_count if len(self.humans) == 2 else 1

    def touch(self, participant: Participant) -> None:
        participant.last_seen = self.clock()

    # ------------------------------------------------------------------ ロビー

    def join(self, name: object) -> Participant:
        if self.phase != PHASE_LOBBY:
            raise GameError("ゲーム中です。終わるまで待ってから参加してください")
        name = clean_text(name, MAX_NAME_LENGTH)
        if not name:
            raise GameError("名前を入れてください")
        if len(self.humans) >= MAX_HUMANS:
            raise GameError(f"参加できるのは {MAX_HUMANS} 人までです")
        taken = {p.name for p in self.participants}
        base, number = name, 2
        while name in taken:
            suffix = str(number)
            name = base[: MAX_NAME_LENGTH - len(suffix)] + suffix
            number += 1
        now = self.clock()
        player = Participant(
            id="p" + secrets.token_hex(4),
            name=name,
            kind="human",
            token=secrets.token_urlsafe(24),
            joined_at=now,
            last_seen=now,
        )
        self.participants.append(player)
        self._bump()
        return player

    def remove(self, pid: str) -> None:
        if self.phase != PHASE_LOBBY:
            raise GameError("ゲーム中は抜けられません。ゲームを中止してからにしてください")
        before = len(self.participants)
        self.participants = [p for p in self.participants if p.id != pid or p.is_ai]
        if len(self.participants) != before:
            self._bump()

    def update_settings(self, data: dict) -> None:
        if self.phase != PHASE_LOBBY:
            raise GameError("設定はゲームの前に変えてください")
        if not isinstance(data, dict):
            raise GameError("設定の形が正しくありません")
        self.settings.update(data)
        self._bump()

    # ------------------------------------------------------------------ はじめる

    def start(self) -> int:
        """ゲームを始める。返り値は必要なお題の数。"""
        if self.phase != PHASE_LOBBY:
            raise GameError("もう始まっています")
        if len(self.humans) < MIN_HUMANS:
            raise GameError(f"{MIN_HUMANS} 人以上集まったら始められます")
        self.participants = self.humans
        self.mode = self.planned_mode()
        self.game_settings = Settings(**asdict(self.settings))
        count = self.planned_ai_count()
        if self.mode == MODE_FIND_AI:
            personas = [AI_PERSONA_BLEND]
        else:
            personas = self.rng.sample(AI_PERSONAS, k=min(count, len(AI_PERSONAS)))
        for index in range(count):
            self.participants.append(
                Participant(
                    id=f"ai{index + 1}",
                    name="AI" if count == 1 else f"AI {index + 1}",
                    kind="ai",
                    persona=personas[index % len(personas)],
                )
            )
        now = self.clock()
        self.started_at = now
        self.game_id = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + secrets.token_hex(3)
        self.status = "playing"
        self.scores = {p.id: 0 for p in self.humans}
        self.phase = PHASE_PREPARING
        self._bump(log=True)
        return self.active_settings.rounds * self.active_settings.odai_per_round

    def provide_odai(self, texts: list[str], source: str) -> None:
        if self.phase != PHASE_PREPARING:
            return
        need = self.active_settings.rounds * self.active_settings.odai_per_round
        cleaned = [clean_text(t, 80) for t in texts]
        cleaned = [t for t in cleaned if t]
        if len(cleaned) < need:
            raise ValueError("お題が足りません")
        self.odai_pool = cleaned[:need]
        self.odai_source = source
        self._begin_round()

    def _begin_round(self) -> None:
        number = len(self.rounds) + 1
        ids = [p.id for p in self.participants]
        picks = self.rng.sample(range(len(ALIASES)), k=len(ids))
        self.rounds.append(RoundState(number=number, aliases=dict(zip(ids, picks))))
        self._begin_odai()

    def _begin_odai(self) -> None:
        rnd = self.current_round
        settings = self.active_settings
        index = len(rnd.odai)
        text = self.odai_pool[(rnd.number - 1) * settings.odai_per_round + index]
        now = self.clock()
        limit = settings.answer_seconds
        deadline = now + limit if limit else None
        span = limit if limit else 60
        odai = OdaiState(text=text, started_at=now, deadline=deadline)
        for ai in self.ais:
            # 人間がだいたい答え終わるころに「回答済み」に見えるようにする（見た目だけ）
            odai.ai_show_at[ai.id] = now + self.rng.uniform(0.25, 0.6) * span
        rnd.odai.append(odai)
        self.phase = PHASE_ANSWERING
        self.ai_request = {
            "game_id": self.game_id,
            "round": rnd.number,
            "index": index,
            "odai": text,
            "ais": [(p.id, p.persona) for p in self.ais],
            "context": self.same_game_examples(),
        }
        self._bump(log=True)

    def take_ai_request(self) -> dict | None:
        request, self.ai_request = self.ai_request, None
        return request

    def same_game_examples(self) -> list[dict]:
        """同じゲームで発表済みのお題と、人間の回答（AI に口調を合わせてもらう手本）。"""
        examples = []
        for rnd in self.rounds:
            for odai in rnd.odai:
                if not odai.closed:
                    continue
                answers = [
                    a.text for pid, a in odai.answers.items()
                    if not a.timed_out and (p := self.get(pid)) and not p.is_ai
                ]
                if answers:
                    examples.append({"odai": odai.text, "answers": answers})
        return examples

    # ------------------------------------------------------------------ 回答

    def submit_answer(self, player: Participant, text: object) -> None:
        odai = self.current_odai
        if self.phase != PHASE_ANSWERING or odai is None or odai.closed:
            raise GameError("いまは回答を受け付けていません")
        if player.is_ai or player.id not in self.scores:
            raise GameError("このゲームの参加者ではありません")
        text = clean_text(text, MAX_ANSWER_LENGTH)
        if not text:
            raise GameError("回答を入れてください")
        now = self.clock()
        if odai.deadline is not None and now > odai.deadline + 2:  # 通信の遅れは 2 秒まで待つ
            raise GameError("時間切れです")
        odai.answers[player.id] = Answer(text=text, submitted_at=now)
        self._bump()
        self._maybe_close()

    def provide_ai_answers(self, round_number: int, index: int, answers: dict[str, str], note: str = "") -> bool:
        rnd = self.current_round
        if rnd is None or rnd.number != round_number or len(rnd.odai) != index + 1:
            return False
        odai = rnd.odai[index]
        if odai.closed or odai.ai_ready:
            return False
        now = self.clock()
        for ai in self.ais:
            text = clean_text(answers.get(ai.id, ""), MAX_ANSWER_LENGTH) or "……"
            odai.answers[ai.id] = Answer(text=text, submitted_at=now)
        odai.ai_ready = True
        odai.ai_note = note
        self._bump()
        self._maybe_close()
        return True

    def close_answers(self) -> None:
        odai = self.current_odai
        if self.phase != PHASE_ANSWERING or odai is None:
            raise GameError("いまは締め切るものがありません")
        odai.force_close = True
        self._bump()
        self._maybe_close()

    def _humans_done(self, odai: OdaiState) -> bool:
        return all(p.id in odai.answers for p in self.humans)

    def _maybe_close(self) -> None:
        odai = self.current_odai
        if self.phase != PHASE_ANSWERING or odai is None or odai.closed or not odai.ai_ready:
            return
        now = self.clock()
        expired = odai.deadline is not None and now >= odai.deadline
        if not (self._humans_done(odai) or expired or odai.force_close):
            return
        for p in self.humans:
            if p.id not in odai.answers:
                odai.answers[p.id] = Answer(text="", submitted_at=now, timed_out=True)
        odai.closed = True
        odai.order = [p.id for p in self.participants]
        self.rng.shuffle(odai.order)
        self.phase = PHASE_REVEAL
        self._bump(log=True)

    def tick(self) -> bool:
        """時計を進めたときの処理。画面の更新が要るときは True。"""
        odai = self.current_odai
        if self.phase != PHASE_ANSWERING or odai is None:
            return False
        now = self.clock()
        before = self.version
        if odai.ai_ready:
            newly_shown = [pid for pid, at in odai.ai_show_at.items() if at <= now]
            for pid in newly_shown:
                del odai.ai_show_at[pid]
            if newly_shown:
                self._bump()
        if odai.deadline is not None and now >= odai.deadline:
            self._maybe_close()
        return self.version != before

    def submitted_count(self, odai: OdaiState) -> int:
        humans = sum(1 for p in self.humans if p.id in odai.answers and not odai.answers[p.id].timed_out)
        if not odai.ai_ready:
            return humans
        if odai.closed or self._humans_done(odai):
            return humans + len(self.ais)
        return humans + sum(1 for p in self.ais if p.id not in odai.ai_show_at)

    # ------------------------------------------------------------------ 進める

    def advance(self) -> None:
        settings = self.active_settings
        rnd = self.current_round
        if self.phase == PHASE_REVEAL:
            if len(rnd.odai) < settings.odai_per_round:
                self._begin_odai()
            else:
                self.phase = PHASE_VOTING
                self._bump(log=True)
        elif self.phase == PHASE_ROUND_RESULT:
            if len(self.rounds) < settings.rounds:
                self._begin_round()
            else:
                self.phase = PHASE_FINAL
                self.status = "finished"
                self.finished_at = self.clock()
                self._bump(log=True)
        else:
            raise GameError("いまは次へ進めません")

    # ------------------------------------------------------------------ 投票

    def alias_of(self, rnd: RoundState, pid: str) -> dict:
        emoji, name = ALIASES[rnd.aliases[pid]]
        return {"key": str(rnd.aliases[pid]), "emoji": emoji, "alias": name}

    def vote(self, player: Participant, alias_key: object) -> None:
        rnd = self.current_round
        if self.phase != PHASE_VOTING or rnd is None:
            raise GameError("いまは投票の時間ではありません")
        if player.id not in self.scores:
            raise GameError("このゲームの参加者ではありません")
        target = next((pid for pid, idx in rnd.aliases.items() if str(idx) == str(alias_key)), None)
        if target is None:
            raise GameError("投票先が見つかりません")
        if target == player.id:
            raise GameError("自分には投票できません")
        rnd.votes[player.id] = target
        self._bump()
        if all(p.id in rnd.votes for p in self.humans):
            self._finish_round()

    def close_votes(self) -> None:
        if self.phase != PHASE_VOTING:
            raise GameError("いまは投票の時間ではありません")
        self._finish_round()

    def _is_correct(self, target: Participant) -> bool:
        return target.is_ai if self.mode == MODE_FIND_AI else not target.is_ai

    def _finish_round(self) -> None:
        rnd = self.current_round
        gained = {p.id: 0 for p in self.humans}
        for voter, target_id in rnd.votes.items():
            target = self.get(target_id)
            if target is None or voter not in gained:
                continue
            correct = self._is_correct(target)
            rnd.correct[voter] = correct
            if correct:
                gained[voter] += POINTS_CORRECT
            if not target.is_ai and target_id != voter:
                gained[target_id] += POINTS_PER_VOTE
        rnd.points = gained
        for pid, value in gained.items():
            self.scores[pid] = self.scores.get(pid, 0) + value
        self.phase = PHASE_ROUND_RESULT
        self._bump(log=True)

    # ------------------------------------------------------------------ 終わる

    def ranking(self) -> list[dict]:
        rows = [{"id": p.id, "name": p.name, "score": self.scores.get(p.id, 0)} for p in self.humans]
        rows.sort(key=lambda r: -r["score"])
        rank = 0
        previous = None
        for position, row in enumerate(rows, start=1):
            if row["score"] != previous:
                rank, previous = position, row["score"]
            row["rank"] = rank
        return rows

    def winners(self) -> list[str]:
        rows = self.ranking()
        if not rows or self.phase != PHASE_FINAL:
            return []
        top = rows[0]["score"]
        return [r["id"] for r in rows if r["score"] == top]

    def abort(self) -> dict:
        """ゲームを中止してロビーへ戻る。それまでの回答を入れたログを返す。"""
        if self.phase == PHASE_LOBBY:
            raise GameError("ゲームは始まっていません")
        if self.status == "playing":
            self.status = "aborted"
            self.finished_at = self.clock()
        log = self.to_log()
        self._to_lobby()
        return log

    def back_to_lobby(self) -> None:
        """最終結果のあと、同じメンバーでロビーへ戻る。"""
        if self.phase != PHASE_FINAL:
            raise GameError("ゲームの途中です")
        self._to_lobby()

    def _to_lobby(self) -> None:
        self.participants = self.humans
        self._reset_game()
        self.log_dirty = False
        self._bump()

    # ------------------------------------------------------------------ ログ

    def to_log(self) -> dict:
        def answer_row(odai: OdaiState, pid: str) -> dict:
            answer = odai.answers[pid]
            return {
                "participant": pid,
                "text": answer.text,
                "timed_out": answer.timed_out,
                "seconds": round(max(0.0, answer.submitted_at - odai.started_at), 1),
            }

        rounds = []
        for rnd in self.rounds:
            rounds.append(
                {
                    "number": rnd.number,
                    "aliases": {pid: "".join(ALIASES[idx]) for pid, idx in rnd.aliases.items()},
                    "odai": [
                        {
                            "text": odai.text,
                            "ai_note": odai.ai_note,
                            "answers": [answer_row(odai, pid) for pid in odai.order],
                        }
                        for odai in rnd.odai
                        if odai.closed
                    ],
                    "votes": [{"voter": v, "target": t} for v, t in rnd.votes.items()] if rnd.points is not None else [],
                    "points": rnd.points if rnd.points is not None else None,
                }
            )
        return {
            "format": 1,
            "id": self.game_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "mode": self.mode,
            "settings": asdict(self.active_settings),
            "odai_source": self.odai_source,
            "participants": [
                {"id": p.id, "name": p.name, "kind": p.kind, "persona": p.persona} for p in self.participants
            ],
            "rounds": rounds,
            "scores": dict(self.scores),
            "winners": self.winners(),
        }

    # ------------------------------------------------------------------ 画面に送る形

    def view(self, viewer: Participant | None = None, *, host: bool = False, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        settings = self.active_settings
        rnd = self.current_round
        odai = self.current_odai
        leader = self.leader
        data: dict = {
            "version": self.version,
            "phase": self.phase,
            "server_time": now,
            "settings": asdict(self.settings),
            "game_settings": asdict(settings),
            "planned_mode": self.planned_mode(),
            "planned_mode_label": MODE_LABELS[self.planned_mode()],
            "planned_ai_count": self.planned_ai_count(),
            "mode": self.mode,
            "mode_label": MODE_LABELS.get(self.mode or "", ""),
            "vote_question": VOTE_QUESTIONS.get(self.mode or "", ""),
            "players": [
                {
                    "id": p.id,
                    "name": p.name,
                    "leader": leader is not None and p.id == leader.id,
                    "online": now - p.last_seen < 30,
                    "score": self.scores.get(p.id),
                }
                for p in self.humans
            ],
            "limits": {"min_humans": MIN_HUMANS, "max_humans": MAX_HUMANS, "answer_max": MAX_ANSWER_LENGTH},
            "points": {"correct": POINTS_CORRECT, "per_vote": POINTS_PER_VOTE},
            "can_control": host or (viewer is not None and leader is not None and viewer.id == leader.id),
        }
        if viewer is not None:
            data["me"] = {"id": viewer.id, "name": viewer.name, "in_game": viewer.id in self.scores}
        if rnd is not None:
            data["round"] = rnd.number
            data["rounds"] = settings.rounds
            data["odai_per_round"] = settings.odai_per_round
            data["aliases"] = [self.alias_of(rnd, pid) for pid in sorted(rnd.aliases, key=lambda k: rnd.aliases[k])]
            if viewer is not None and viewer.id in rnd.aliases:
                data["me"]["alias"] = self.alias_of(rnd, viewer.id)
            data["revealed"] = [
                {
                    "number": i + 1,
                    "odai": o.text,
                    "answers": [
                        {**self.alias_of(rnd, pid), "text": o.answers[pid].text, "timed_out": o.answers[pid].timed_out}
                        for pid in o.order
                    ],
                }
                for i, o in enumerate(rnd.odai)
                if o.closed
            ]
        if odai is not None and self.phase in (PHASE_ANSWERING, PHASE_REVEAL):
            data["odai"] = {
                "number": len(rnd.odai),
                "text": odai.text,
                "deadline": odai.deadline,
                "submitted": self.submitted_count(odai),
                "total": len(self.participants),
                "waiting_ai": odai.deadline is not None and now >= odai.deadline and not odai.ai_ready,
            }
            if viewer is not None and viewer.id in odai.answers:
                data["odai"]["my_answer"] = odai.answers[viewer.id].text
        if self.phase == PHASE_VOTING and rnd is not None:
            data["voting"] = {
                "voted": sum(1 for p in self.humans if p.id in rnd.votes),
                "total": len(self.humans),
                "voted_names": [p.name for p in self.humans if p.id in rnd.votes],
            }
            if viewer is not None and viewer.id in rnd.votes:
                data["voting"]["my_vote"] = str(rnd.aliases[rnd.votes[viewer.id]])
        if self.phase in (PHASE_ROUND_RESULT, PHASE_FINAL) and rnd is not None and rnd.points is not None:
            data["result"] = self._round_result(rnd)
            data["review"] = self._review(viewer)
        if self.phase in (PHASE_ROUND_RESULT, PHASE_FINAL, PHASE_VOTING, PHASE_REVEAL, PHASE_ANSWERING):
            data["ranking"] = self.ranking()
        if self.phase == PHASE_FINAL:
            data["winners"] = [self.get(pid).name for pid in self.winners()]
        return data

    def _review(self, viewer: Participant | None) -> list[dict]:
        """結果発表のあとに見返す、終わったラウンドの全回答（だれの回答か・AI かつき）。新しいラウンドが先。

        投票が締め切られたラウンドだけを出すので、まだ正体を伏せているラウンドの答えは漏れない。
        """
        rounds = []
        for rnd in reversed(self.rounds):
            if rnd.points is None:
                continue
            rounds.append(
                {
                    "round": rnd.number,
                    "odai": [
                        {
                            "number": i + 1,
                            "text": o.text,
                            "answers": [
                                {
                                    **self.alias_of(rnd, pid),
                                    "name": self.get(pid).name,
                                    "is_ai": self.get(pid).is_ai,
                                    "mine": viewer is not None and pid == viewer.id,
                                    "text": o.answers[pid].text,
                                    "timed_out": o.answers[pid].timed_out,
                                }
                                for pid in o.order
                            ],
                        }
                        for i, o in enumerate(rnd.odai)
                        if o.closed
                    ],
                }
            )
        return rounds

    def _round_result(self, rnd: RoundState) -> dict:
        reveal = []
        for pid in sorted(rnd.aliases, key=lambda k: rnd.aliases[k]):
            p = self.get(pid)
            voters = [self.get(v).name for v, t in rnd.votes.items() if t == pid]
            reveal.append(
                {
                    **self.alias_of(rnd, pid),
                    "name": p.name,
                    "is_ai": p.is_ai,
                    "voted_by": voters,
                    "gained": (rnd.points or {}).get(pid),
                    "correct": rnd.correct.get(pid),
                    "vote": self.alias_of(rnd, rnd.votes[pid]) if pid in rnd.votes else None,
                }
            )
        return {"round": rnd.number, "reveal": reveal}
