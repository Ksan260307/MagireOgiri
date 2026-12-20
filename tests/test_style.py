from magireogiri.style import build_profile


def make_log(mode="find_ai", votes=(), answers=None):
    answers = answers or [
        ("p1", "ネコが店長w", False),
        ("p2", "全部温めてくる。", False),
        ("p3", "", True),
        ("ai1", "店員が全員ロボットで接客が完璧すぎる", False),
    ]
    return {
        "format": 1,
        "id": "20261220-120000-abcdef",
        "status": "finished",
        "mode": mode,
        "participants": [
            {"id": "p1", "name": "a", "kind": "human"},
            {"id": "p2", "name": "b", "kind": "human"},
            {"id": "p3", "name": "c", "kind": "human"},
            {"id": "ai1", "name": "AI", "kind": "ai"},
        ],
        "rounds": [
            {
                "number": 1,
                "odai": [{"text": "こんなコンビニはイヤだ", "ai_note": "", "answers": [
                    {"participant": pid, "text": text, "timed_out": timed_out} for pid, text, timed_out in answers
                ]}],
                "votes": [{"voter": v, "target": t} for v, t in votes],
            }
        ],
    }


def test_profile_learns_human_style_and_skips_timeouts():
    profile = build_profile([make_log()])
    assert profile.games == 1
    assert [a["text"] for a in profile.human_answers] == ["ネコが店長w", "全部温めてくる。"]
    stats = profile.stats
    assert stats["w_ratio"] == 0.5
    assert stats["period_ratio"] == 0.5
    assert stats["avg_length"] == 7.0


def test_ai_answer_caught_by_majority_is_a_bad_example():
    log = make_log(votes=[("p1", "ai1"), ("p2", "ai1"), ("p3", "p1")])
    profile = build_profile([log])
    assert [c["text"] for c in profile.caught] == ["店員が全員ロボットで接客が完璧すぎる"]
    assert profile.caught[0]["caught"] == 2 and profile.caught[0]["voters"] == 3
    assert profile.passed == []
    guidance = profile.guidance()
    assert "見抜かれた回答" in guidance and "3 人中 2 人" in guidance


def test_ai_answer_nobody_caught_is_a_good_example():
    log = make_log(votes=[("p1", "p2"), ("p2", "p3"), ("p3", "p1")])
    profile = build_profile([log])
    assert [c["text"] for c in profile.passed] == ["店員が全員ロボットで接客が完璧すぎる"]


def test_find_human_votes_for_ai_mean_it_passed():
    log = make_log(mode="find_human", votes=[("p1", "ai1"), ("p2", "ai1")])
    log["participants"] = [p for p in log["participants"] if p["id"] != "p3"]
    profile = build_profile([log])
    assert len(profile.passed) == 1 and profile.caught == []


def test_rounds_without_votes_and_fallback_answers_are_not_judged():
    profile = build_profile([make_log(votes=())])
    assert profile.caught == [] and profile.passed == []
    log = make_log(votes=[("p1", "ai1"), ("p2", "ai1")])
    log["rounds"][0]["odai"][0]["ai_note"] = "fallback"
    assert build_profile([log]).caught == []


def test_guidance_puts_same_game_answers_first():
    profile = build_profile([make_log()])
    text = profile.guidance([{"odai": "今日のお題", "answers": ["はい", "いいえ"]}])
    assert text.index("この場の人間の回答") < text.index("過去 1 ゲーム")
    assert "お題「今日のお題」→ はい / いいえ" in text


def test_empty_profile():
    profile = build_profile([])
    assert profile.empty
    assert profile.guidance() == ""
    assert profile.summary()["human_answers"] == 0
