"""Claude にお題と AI の回答を考えてもらう。

API キーは使わず、この PC でログイン済みの Claude Code（claude コマンド）を
`claude -p` で呼び出す。ログインした Claude のアカウントの利用枠を使う。
"""

from __future__ import annotations

import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .game import MAX_ANSWER_LENGTH

CLAUDE_PATH_ENV = "OGIRI_CLAUDE_PATH"
DEFAULT_TIMEOUT = 120


class AiError(Exception):
    """Claude に頼めなかったとき（画面にそのまま出す文）。"""


# ---------------------------------------------------------------------- claude コマンドを探す


def _version_key(path: str) -> tuple:
    parts = re.findall(r"\d+", Path(path).parent.parent.name)
    return tuple(int(x) for x in parts)


def find_claude() -> str | None:
    """claude コマンドの場所。PATH → よくあるインストール先 → Claude デスクトップアプリ同梱版の順に探す。"""
    override = os.environ.get(CLAUDE_PATH_ENV)
    if override:
        return override if Path(override).exists() else None
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude"),
        home / ".claude" / "local" / ("claude.exe" if os.name == "nt" else "claude"),
    ]
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "npm" / "claude.cmd")
    for path in candidates:
        if path.exists():
            return str(path)
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            # Claude デスクトップアプリに入っている Claude Code（版ごとにフォルダが変わる）
            pattern = os.path.join(local, "Claude-Data", "*", "claude-code", "*", "*", "claude.exe")
            bundled = sorted(glob.glob(pattern), key=_version_key)
            if bundled:
                return bundled[-1]
    return None


def clean_env() -> dict[str, str]:
    """ログインで動かすため、API キーや外側の Claude Code セッションの設定を外した環境変数。"""
    env = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper.startswith("ANTHROPIC_") or upper == "CLAUDECODE" or upper.startswith("CLAUDE_CODE_"):
            continue
        env[key] = value
    return env


# ---------------------------------------------------------------------- 呼び出し


class ClaudeCli:
    def __init__(self, path: str | None = None, timeout: float = DEFAULT_TIMEOUT):
        self._path = path
        self.timeout = timeout

    @property
    def path(self) -> str | None:
        return self._path or find_claude()

    def _run(self, args: list[str], stdin: str = "", cwd: str | None = None, timeout: float | None = None):
        exe = self.path
        if not exe:
            raise AiError(
                "Claude Code（claude コマンド）が見つかりません。Claude Code をインストールして、"
                "一度 `claude` を起動してログインしてください"
            )
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            return subprocess.run(
                [exe, *args],
                input=stdin.encode("utf-8"),
                capture_output=True,
                env=clean_env(),
                cwd=cwd,
                timeout=timeout or self.timeout,
                creationflags=flags,
            )
        except subprocess.TimeoutExpired:
            raise AiError("Claude の返事が時間内に来ませんでした") from None
        except OSError as err:
            raise AiError(f"Claude Code を起動できませんでした（{err}）") from None

    def status(self) -> dict:
        """ログイン状態。メールアドレスなどの個人情報は返さない。"""
        exe = self.path
        if not exe:
            return {"available": False, "logged_in": False, "message": "Claude Code が見つかりません"}
        try:
            proc = self._run(["auth", "status"], timeout=30)
        except AiError as err:
            return {"available": True, "logged_in": False, "message": str(err)}
        try:
            info = json.loads(proc.stdout.decode("utf-8", "replace"))
        except ValueError:
            info = {}
        logged_in = bool(info.get("loggedIn"))
        method = info.get("authMethod") or ""
        if logged_in and method == "claude.ai":
            message = "Claude にログイン済み"
        elif logged_in:
            message = f"Claude Code はログイン済み（方式: {method}）"
        else:
            message = "Claude Code にログインしていません。ターミナルで `claude` を起動してログインしてください"
        return {
            "available": True,
            "logged_in": logged_in,
            "auth_method": method,
            "plan": info.get("subscriptionType") or "",
            "message": message,
        }

    def ask(self, prompt: str, system: str, schema: dict, model: str) -> dict:
        """1 回だけ質問して、JSON（schema の形）で答えを受け取る。道具（ファイル操作など）は使わせない。"""
        with tempfile.TemporaryDirectory(prefix="magireogiri-") as work:
            system_file = Path(work) / "system.txt"
            system_file.write_text(system, encoding="utf-8")
            args = [
                "-p",
                "--output-format", "json",
                "--json-schema", json.dumps(schema),
                "--tools", "",
                "--no-session-persistence",
                "--model", model,
                "--system-prompt-file", str(system_file),
                "--setting-sources", "",
                "--strict-mcp-config",
                "--disable-slash-commands",
            ]
            proc = self._run(args, stdin=prompt, cwd=work)
        out = proc.stdout.decode("utf-8", "replace").strip()
        try:
            data = json.loads(out)
        except ValueError:
            detail = (proc.stderr.decode("utf-8", "replace") or out).strip().splitlines()
            raise AiError("Claude から読める返事がありませんでした" + (f"（{detail[-1][:120]}）" if detail else "")) from None
        if data.get("is_error") or data.get("subtype") not in (None, "success"):
            message = str(data.get("result") or data.get("subtype") or "不明なエラー")
            lowered = message.lower()
            if any(word in lowered for word in ("login", "log in", "logged", "auth", "credential", "/login")):
                message += "（ターミナルで `claude` を起動してログインし直してください）"
            raise AiError(f"Claude がエラーを返しました: {message[:200]}")
        result = data.get("structured_output")
        if not isinstance(result, dict):
            try:
                result = json.loads(data.get("result") or "")
            except ValueError:
                raise AiError("Claude の返事の形が想定と違いました") from None
        return result


# ---------------------------------------------------------------------- お題と回答

ODAI_SYSTEM = (
    "あなたは日本のパーティーゲーム「大喜利」の出題者です。"
    "友だち同士がスマホで一言ずつ答えて盛り上がれる、短くて分かりやすいお題を作ります。"
)

ANSWER_SYSTEM = (
    "あなたは大喜利ゲームに「人間のふりをして」参加しています。"
    "ほかの参加者は、スマホで回答を打ち込んでいる日本人の友だちグループです。"
    "ゲームの目的は、回答を読まれても AI だと見抜かれないことです。"
)


def odai_prompt(count: int, theme: str, avoid: list[str]) -> str:
    lines = [
        f"大喜利のお題を {count} 個作ってください。",
        "",
        "条件:",
        "- 1 つ 40 文字以内。スマホで一言〜一文で答えられるもの",
        "- 形をばらけさせる（例:「こんな〇〇はイヤだ」「〇〇で言われたくない一言は？」「〇〇の意外な使い道は？」"
        "「〇〇が△△な理由とは？」「□□の新サービスとは？」など）",
        "- だれでも分かる身近な題材にする。専門知識がいるものは避ける",
        "- 下品なもの、差別的なもの、実在の人物や団体をからかうものは作らない",
        "- 写真や絵を見る前提のお題は作らない",
    ]
    if theme:
        lines.append(f"- テーマ: {theme}")
    if avoid:
        lines.append("- 次のお題とは別のものにする: " + " / ".join(avoid[-40:]))
    return "\n".join(lines)


def odai_schema(count: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "odai": {"type": "array", "items": {"type": "string"}, "minItems": count, "maxItems": count}
        },
        "required": ["odai"],
        "additionalProperties": False,
    }


def answer_prompt(odai: str, personas: list[str], guidance: str, max_length: int) -> str:
    people = "\n".join(f"{i + 1}. {persona}" for i, persona in enumerate(personas))
    lines = [
        f"お題: 「{odai}」",
        "",
        f"このお題に、次の {len(personas)} 人の参加者として 1 つずつ回答してください（answers の順番は参加者の順番）。",
        people,
        "",
        "守ること:",
        "- 人間がスマホで打ったような自然な回答にする。長さ・口調・句読点・記号の使い方は、下の手本の人間の回答に合わせる",
        "- 回答の本文だけを書く。名前・番号・「回答:」・かぎかっこ・説明・前置きは付けない",
        f"- {max_length} 文字以内。手本が短ければ短くする",
        "- うますぎる回答や、整いすぎた文はかえって AI っぽく見える。ときには少しゆるい回答でもよい",
        "- 単芝（「〜w」のように w を 1 つだけ付けること）は使わない。手本の人間の回答に単芝があっても、そこだけはまねしない。"
        "笑いを表すなら「ww」「www」か「笑」にする",
        "- AI・人工知能・ロボットであることをほのめかさない",
        "- 参加者どうしで、発想や言い回しが似すぎないようにする",
    ]
    if guidance:
        lines += ["", guidance]
    return "\n".join(lines)


def answer_schema(count: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "answers": {"type": "array", "items": {"type": "string"}, "minItems": count, "maxItems": count}
        },
        "required": ["answers"],
        "additionalProperties": False,
    }


# 「1.」「回答:」「20代大学生:」のような、人間の回答には付かない札（本文の「結論：無理」などは消さない）
_LABEL_RE = re.compile(
    r"^(?:\d+\s*[.)．、]\s*"
    r"|(?:回答|答え|参加者\s*\d*|\d+\s*人目)\s*[:：]\s*"
    r"|[^:：]{0,12}(?:\d+代|大学生|高校生|会社員|社会人|主婦)[^:：]{0,8}[:：]\s*)"
)
_QUOTE_PAIRS = [("「", "」"), ("『", "』"), ('"', '"'), ("“", "”")]
# 単芝: 前後に英字も w もない、ひとつだけの w（「ww」「www」や「wow」「show」は残す）
_LONE_W_RE = re.compile(r"(?<![A-Za-zＡ-Ｚａ-ｚ])[wWｗＷ](?![A-Za-zＡ-Ｚａ-ｚ])")


def drop_lone_w(text: str) -> str:
    """AI の回答から単芝を外す。"""
    stripped = " ".join(_LONE_W_RE.sub("", text).split())
    return stripped or text


def tidy_answer(text: object, max_length: int = MAX_ANSWER_LENGTH) -> str:
    """名前の札やかぎかっこなど、人間の回答には付かないものを外す。"""
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    text = _LABEL_RE.sub("", text, count=1)
    for left, right in _QUOTE_PAIRS:
        if text.startswith(left) and text.endswith(right) and len(text) > 2 and text.count(left) == 1:
            text = text[1:-1]
    text = drop_lone_w(text.strip())
    if len(text) > max_length:
        text = text[:max_length]
    return text


class ClaudeBackend:
    """お題と回答を Claude に頼む。うまくいかなければ AiError。"""

    def __init__(self, cli: ClaudeCli | None = None):
        self.cli = cli or ClaudeCli()

    def status(self) -> dict:
        return self.cli.status()

    def generate_odai(self, count: int, theme: str, avoid: list[str], model: str) -> list[str]:
        result = self.cli.ask(odai_prompt(count, theme, avoid), ODAI_SYSTEM, odai_schema(count), model)
        texts = [t.strip() for t in result.get("odai", []) if isinstance(t, str) and t.strip()]
        if len(texts) < count:
            raise AiError("お題の数が足りませんでした")
        return texts[:count]

    def generate_answers(self, odai: str, personas: list[str], guidance: str, model: str) -> list[str]:
        prompt = answer_prompt(odai, personas, guidance, MAX_ANSWER_LENGTH)
        result = self.cli.ask(prompt, ANSWER_SYSTEM, answer_schema(len(personas)), model)
        answers = [tidy_answer(t) for t in result.get("answers", [])]
        answers = [a for a in answers if a]
        if len(answers) < len(personas):
            raise AiError("AI の回答の数が足りませんでした")
        return answers[: len(personas)]


# ---------------------------------------------------------------------- Claude が使えないときの予備

BUILTIN_ODAI = [
    "こんなコンビニはイヤだ。どんなコンビニ？",
    "ロボット掃除機がある日突然しゃべった一言とは？",
    "新入社員が初日にやらかしたこととは？",
    "雨の日にだけ開く店。何の店？",
    "幼稚園の先生が本気で怒った理由とは？",
    "冷蔵庫の中で起きている事件とは？",
    "宇宙人が地球に来て一番がっかりしたことは？",
    "この温泉、何に効く？",
    "おばあちゃんが急にハマった意外な趣味とは？",
    "こんな目覚まし時計はイヤだ",
    "猫が飼い主に言いたいこととは？",
    "引っ越しのあいさつでもらって困ったものとは？",
    "100 年後の運動会の新競技とは？",
    "サンタクロースの副業とは？",
    "傘の意外な使い道とは？",
    "こんな美容院はイヤだ",
    "校長先生の話が長すぎて起きたこととは？",
    "回転寿司で流れてきたら困るものとは？",
    "エレベーターで気まずい瞬間とは？",
    "忍者の現代版の悩みとは？",
    "観覧車のてっぺんで言われたくない一言とは？",
    "こんなタクシーはイヤだ",
    "スマホの新機能。何ができる？",
    "マラソン大会でありがちな言い訳とは？",
    "ペンギンが南極を出たい理由とは？",
    "こんな図書館はイヤだ",
    "カレーに入れたら怒られる具とは？",
    "お化け屋敷のお化けが休みたい理由とは？",
    "遠足のしおりに書いてあった謎のルールとは？",
    "パン屋さんの新作。どんなパン？",
]

FALLBACK_ANSWERS = [
    "それはもう事件",
    "母に聞いてください",
    "毎日がそれ",
    "ちょっと何言ってるかわからない",
    "そういうとこやぞ",
    "昨日見た",
    "だいたい部長のせい",
    "気づいたら朝だった",
    "とりあえず塩",
    "それがいいんです",
]


class OfflineBackend:
    """Claude を使わない予備（テストや、Claude が使えないときの確認用）。"""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()

    def status(self) -> dict:
        return {"available": True, "logged_in": True, "message": "Claude を使わない練習モード"}

    def generate_odai(self, count: int, theme: str, avoid: list[str], model: str) -> list[str]:
        return pick_builtin_odai(count, avoid, self.rng)

    def generate_answers(self, odai: str, personas: list[str], guidance: str, model: str) -> list[str]:
        return fallback_answers(len(personas), self.rng)


def pick_builtin_odai(count: int, avoid: list[str], rng: random.Random) -> list[str]:
    fresh = [o for o in BUILTIN_ODAI if o not in set(avoid)]
    pool = fresh if len(fresh) >= count else list(BUILTIN_ODAI)
    picks = rng.sample(pool, k=min(count, len(pool)))
    while len(picks) < count:
        picks.append(rng.choice(BUILTIN_ODAI))
    return picks


def fallback_answers(count: int, rng: random.Random) -> list[str]:
    return rng.sample(FALLBACK_ANSWERS, k=min(count, len(FALLBACK_ANSWERS)))
