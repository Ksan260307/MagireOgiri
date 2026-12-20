"""過去の回答ログから「この仲間の回答の傾向」を学び、AI への手本にする。

学ぶもの:
- 人間の回答の長さ・「w」や絵文字・句読点などの癖と、実際の回答例
- 過去に AI が出した回答のうち、見抜かれたもの（避ける）と見抜かれなかったもの（参考にする）

モデル自体を作り変えるのではなく、毎回の依頼に「傾向」と「手本」を添えて回答を寄せる方式。
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

MAX_GAMES = 30
MAX_EXAMPLES = 15
MAX_AI_EXAMPLES = 6

_W_RE = re.compile(r"[wｗ]{1,}$|[wｗ]{2,}|笑|草")
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def _ratio(count: int, total: int) -> float:
    return round(count / total, 2) if total else 0.0


@dataclass
class StyleProfile:
    games: int = 0
    human_answers: list[dict] = field(default_factory=list)  # {"odai", "text"} 新しい順
    caught: list[dict] = field(default_factory=list)  # 見抜かれた AI の回答 {"odai", "text", "caught", "voters"}
    passed: list[dict] = field(default_factory=list)  # 見抜かれなかった AI の回答
    stats: dict = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.human_answers and not self.caught and not self.passed

    def summary(self) -> dict:
        return {
            "games": self.games,
            "human_answers": len(self.human_answers),
            "ai_caught": len(self.caught),
            "ai_passed": len(self.passed),
            "stats": self.stats,
            "examples": self.human_answers[:5],
        }

    def guidance(self, same_game: list[dict] | None = None) -> str:
        """AI への依頼に添える文。same_game は同じゲームで発表済みのお題と人間の回答。"""
        parts = []
        if same_game:
            parts.append("## この場の人間の回答（同じゲームの前のお題。いちばん大事な手本）")
            for item in same_game[-6:]:
                parts.append(f"- お題「{item['odai']}」→ " + " / ".join(item["answers"]))
        if self.human_answers:
            s = self.stats
            parts.append(f"## この仲間の過去 {self.games} ゲームの回答の傾向（人間の回答 {len(self.human_answers)} 件から）")
            parts.append(
                f"- 長さ: 平均 {s['avg_length']} 文字、中央値 {s['median_length']} 文字"
                f"（短いもの {s['short_ratio']:.0%}・長いもの {s['long_ratio']:.0%}）"
            )
            parts.append(
                f"- 「w」「笑」「草」を使う割合 {s['w_ratio']:.0%}、絵文字 {s['emoji_ratio']:.0%}、"
                f"「！」{s['exclaim_ratio']:.0%}、「？」{s['question_ratio']:.0%}、"
                f"句点「。」で終わる割合 {s['period_ratio']:.0%}"
            )
            parts.append("- 実際の回答の例:")
            for item in self.human_answers[:MAX_EXAMPLES]:
                parts.append(f"  - お題「{item['odai']}」→ {item['text']}")
        if self.caught:
            parts.append("## 過去に AI だと見抜かれた回答（こういう回答は避ける）")
            for item in self.caught[:MAX_AI_EXAMPLES]:
                parts.append(f"- お題「{item['odai']}」→ {item['text']}（{item['voters']} 人中 {item['caught']} 人に見抜かれた）")
        if self.passed:
            parts.append("## 過去に AI だと見抜かれなかった回答（この調子は参考にしてよい）")
            for item in self.passed[:MAX_AI_EXAMPLES]:
                parts.append(f"- お題「{item['odai']}」→ {item['text']}")
        return "\n".join(parts)


def _ai_round_outcomes(log: dict, rnd: dict) -> list[tuple[str, int, int]]:
    """そのラウンドの AI ごとの（参加者 id, 見抜いた人数, 投票した人数）。"""
    kinds = {p["id"]: p.get("kind") for p in log.get("participants", [])}
    votes = rnd.get("votes") or []
    if not votes:
        return []
    voters = len({v["voter"] for v in votes})
    results = []
    for pid, kind in kinds.items():
        if kind != "ai":
            continue
        votes_for = sum(1 for v in votes if v["target"] == pid)
        if log.get("mode") == "find_human":
            # 人間探しでは、AI に票が入った＝人間だと思われた＝見抜かれなかった
            caught = voters - votes_for
        else:
            caught = votes_for
        results.append((pid, caught, voters))
    return results


def build_profile(logs: list[dict], max_games: int = MAX_GAMES) -> StyleProfile:
    """logs は新しい順。"""
    profile = StyleProfile()
    texts: list[str] = []
    for log in logs[:max_games]:
        kinds = {p["id"]: p.get("kind") for p in log.get("participants", [])}
        used = False
        for rnd in log.get("rounds", []):
            outcomes = {pid: (caught, voters) for pid, caught, voters in _ai_round_outcomes(log, rnd)}
            for odai in rnd.get("odai", []):
                for answer in odai.get("answers", []):
                    text = (answer.get("text") or "").strip()
                    if not text or answer.get("timed_out"):
                        continue
                    kind = kinds.get(answer.get("participant"))
                    if kind == "human":
                        profile.human_answers.append({"odai": odai.get("text", ""), "text": text})
                        texts.append(text)
                        used = True
                    elif kind == "ai" and answer.get("participant") in outcomes and odai.get("ai_note") != "fallback":
                        caught, voters = outcomes[answer["participant"]]
                        row = {"odai": odai.get("text", ""), "text": text, "caught": caught, "voters": voters}
                        if voters and caught * 2 > voters:
                            profile.caught.append(row)
                        elif caught == 0:
                            profile.passed.append(row)
        if used:
            profile.games += 1
    if texts:
        lengths = [len(t) for t in texts]
        total = len(texts)
        profile.stats = {
            "avg_length": round(statistics.mean(lengths), 1),
            "median_length": round(statistics.median(lengths), 1),
            "short_ratio": _ratio(sum(1 for n in lengths if n <= 10), total),
            "long_ratio": _ratio(sum(1 for n in lengths if n >= 30), total),
            "w_ratio": _ratio(sum(1 for t in texts if _W_RE.search(t)), total),
            "emoji_ratio": _ratio(sum(1 for t in texts if _EMOJI_RE.search(t)), total),
            "exclaim_ratio": _ratio(sum(1 for t in texts if "!" in t or "！" in t), total),
            "question_ratio": _ratio(sum(1 for t in texts if "?" in t or "？" in t), total),
            "period_ratio": _ratio(sum(1 for t in texts if t.endswith("。")), total),
        }
    return profile
