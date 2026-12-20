import json
import subprocess
import sys

import pytest

from magireogiri import ai
from magireogiri.ai import AiError, ClaudeBackend, ClaudeCli, clean_env, find_claude, tidy_answer


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("「ネコが店長」", "ネコが店長"),
        ("1. ネコが店長", "ネコが店長"),
        ("20代大学生: ネコが店長ww", "ネコが店長ww"),
        ("回答：全部温めてくる", "全部温めてくる"),
        ("結論：無理", "結論：無理"),  # 本文のコロンは消さない
        ("「店長」が「猫」", "「店長」が「猫」"),
        ("  改行\nあり  ", "改行 あり"),
        ("あ" * 80, "あ" * 60),
        (None, ""),
    ],
)
def test_tidy_answer(raw, expected):
    assert tidy_answer(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("店長呼んでくるねw", "店長呼んでくるね"),  # 単芝は外す
        ("店長呼んでくるねｗ", "店長呼んでくるね"),
        ("無理w。帰る", "無理。帰る"),
        ("それな w 知ってた", "それな 知ってた"),
        ("店長呼んでくるねww", "店長呼んでくるねww"),  # 2 つ以上は残す
        ("草www", "草www"),
        ("Wi-Fi が w", "Wi-Fi が"),
        ("wowって言う", "wowって言う"),  # 英単語は残す
        ("w", "w"),  # w しかないときは消して空にしない
    ],
)
def test_ai_answers_never_use_lone_w(raw, expected):
    assert tidy_answer(raw) == expected


def test_answer_prompt_forbids_lone_w():
    assert "単芝" in ai.answer_prompt("お題", ["大学生"], "", 60)


def test_clean_env_removes_api_keys_and_parent_session(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://proxy")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "x")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/keep/me")
    env = clean_env()
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_BASE_URL" not in env
    assert "CLAUDECODE" not in env and "CLAUDE_CODE_ENTRYPOINT" not in env
    assert env["CLAUDE_CONFIG_DIR"] == "/keep/me"


def test_find_claude_override(monkeypatch, tmp_path):
    exe = tmp_path / "claude.exe"
    exe.write_text("")
    monkeypatch.setenv("OGIRI_CLAUDE_PATH", str(exe))
    assert find_claude() == str(exe)
    monkeypatch.setenv("OGIRI_CLAUDE_PATH", str(tmp_path / "missing.exe"))
    assert find_claude() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Claude デスクトップアプリの置き場所は Windows のもの")
def test_find_claude_desktop_bundle(monkeypatch, tmp_path):
    monkeypatch.delenv("OGIRI_CLAUDE_PATH", raising=False)
    monkeypatch.setattr(ai.shutil, "which", lambda name: None)
    monkeypatch.setattr(ai.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    for version in ("2.1.9", "2.1.353", "2.1.40"):
        folder = tmp_path / "local" / "Claude-Data" / "claude_x" / "claude-code" / version / "abc"
        folder.mkdir(parents=True)
        (folder / "claude.exe").write_text("")
    assert "2.1.353" in find_claude()


class FakeRun:
    def __init__(self, payload, returncode=0, stderr=b""):
        self.payload = payload
        self.returncode = returncode
        self.stderr = stderr
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        stdout = self.payload if isinstance(self.payload, bytes) else json.dumps(self.payload).encode("utf-8")
        return subprocess.CompletedProcess(cmd, self.returncode, stdout=stdout, stderr=self.stderr)


def test_ask_uses_login_safe_flags_and_stdin(monkeypatch):
    fake = FakeRun({"type": "result", "subtype": "success", "is_error": False, "structured_output": {"odai": ["a", "b"]}})
    monkeypatch.setattr(ai.subprocess, "run", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-pass")
    cli = ClaudeCli(path="claude-test")
    assert ClaudeBackend(cli).generate_odai(2, "学校", ["古いお題"], "haiku") == ["a", "b"]
    cmd, kwargs = fake.calls[0]
    assert cmd[0] == "claude-test" and "-p" in cmd
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "haiku"
    assert "--no-session-persistence" in cmd and "--system-prompt-file" in cmd
    assert "--bare" not in cmd  # --bare はログインを読まない
    prompt = kwargs["input"].decode("utf-8")
    assert "テーマ: 学校" in prompt and "古いお題" in prompt
    assert "ANTHROPIC_API_KEY" not in kwargs["env"]


def test_ask_falls_back_to_result_text(monkeypatch):
    fake = FakeRun({"subtype": "success", "is_error": False, "result": json.dumps({"answers": ["「やあ」", "2. どうも"]})})
    monkeypatch.setattr(ai.subprocess, "run", fake)
    answers = ClaudeBackend(ClaudeCli(path="c")).generate_answers("お題", ["人1", "人2"], "", "sonnet")
    assert answers == ["やあ", "どうも"]


def test_ask_reports_errors(monkeypatch):
    monkeypatch.setattr(ai.subprocess, "run", FakeRun({"subtype": "error_during_execution", "is_error": True, "result": "Not logged in"}))
    with pytest.raises(AiError, match="ログイン"):
        ClaudeCli(path="c").ask("p", "s", {}, "sonnet")
    monkeypatch.setattr(ai.subprocess, "run", FakeRun(b"not json", stderr=b"boom"))
    with pytest.raises(AiError, match="boom"):
        ClaudeCli(path="c").ask("p", "s", {}, "sonnet")


def test_too_few_answers_is_an_error(monkeypatch):
    monkeypatch.setattr(ai.subprocess, "run", FakeRun({"subtype": "success", "structured_output": {"answers": ["ひとつ"]}}))
    with pytest.raises(AiError):
        ClaudeBackend(ClaudeCli(path="c")).generate_answers("お題", ["a", "b"], "", "sonnet")


def test_timeout_and_missing_command(monkeypatch):
    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(ai.subprocess, "run", slow)
    with pytest.raises(AiError, match="時間内"):
        ClaudeCli(path="c").ask("p", "s", {}, "sonnet")
    monkeypatch.setattr(ai, "find_claude", lambda: None)
    with pytest.raises(AiError, match="見つかりません"):
        ClaudeCli().ask("p", "s", {}, "sonnet")
    assert ClaudeCli().status()["available"] is False


def test_status_hides_personal_details(monkeypatch):
    info = {"loggedIn": True, "authMethod": "claude.ai", "email": "someone@example.com", "orgName": "x", "subscriptionType": "pro"}
    monkeypatch.setattr(ai.subprocess, "run", FakeRun(info))
    status = ClaudeCli(path="c").status()
    assert status["logged_in"] is True and status["plan"] == "pro"
    assert "someone@example.com" not in json.dumps(status)


def test_prompts_mention_rules():
    prompt = ai.answer_prompt("お題X", ["大学生", "会社員"], "## 手本\n- あ", 60)
    assert "お題X" in prompt and "1. 大学生" in prompt and "2. 会社員" in prompt and "## 手本" in prompt
    assert ai.answer_schema(2)["properties"]["answers"]["minItems"] == 2


def test_builtin_odai_avoid_recent():
    import random

    picks = ai.pick_builtin_odai(5, ai.BUILTIN_ODAI[:20], random.Random(1))
    assert len(picks) == 5 and not set(picks) & set(ai.BUILTIN_ODAI[:20])
    assert len(ai.pick_builtin_odai(50, [], random.Random(1))) == 50
