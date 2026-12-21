import json

import pytest

from magireogiri.game import (
    MODE_FIND_AI,
    MODE_FIND_HUMAN,
    PHASE_ANSWERING,
    PHASE_FINAL,
    PHASE_LOBBY,
    PHASE_PREPARING,
    PHASE_REVEAL,
    PHASE_ROUND_RESULT,
    PHASE_VOTING,
    GameError,
    clean_text,
)

from .conftest import ai_ids, alias_key, answer_all

ODAI = [f"お題{i}" for i in range(20)]


def start(room, odai=ODAI):
    need = room.start()
    room.provide_odai(odai[:need], "claude")
    return need


# ---------------------------------------------------------------- ロビー


def test_join_cleans_names_and_avoids_duplicates(make_room):
    room, players = make_room(names=("  たろう\n ", "たろう", "あいうえおかきくけこさしすせ"))
    assert [p.name for p in players] == ["たろう", "たろう2", "あいうえおかきくけこさし"]
    assert room.leader is players[0]
    assert room.by_token(players[1].token) is players[1]
    assert room.by_token("nope") is None


def test_join_rejects_empty_and_full(make_room):
    room, _ = make_room(names=[f"p{i}" for i in range(10)])
    with pytest.raises(GameError):
        room.join("11人目")
    room2, _ = make_room(names=())
    with pytest.raises(GameError):
        room2.join("   ")


def test_mode_depends_on_number_of_humans(make_room):
    room, _ = make_room(names=("a", "b"), ai_count=3)
    assert room.planned_mode() == MODE_FIND_HUMAN and room.planned_ai_count() == 3
    room.join("c")
    assert room.planned_mode() == MODE_FIND_AI and room.planned_ai_count() == 1


def test_need_two_humans(make_room):
    room, _ = make_room(names=("ひとり",))
    with pytest.raises(GameError):
        room.start()


def test_settings_are_clamped(make_room):
    room, _ = make_room()
    room.update_settings({"rounds": 99, "odai_per_round": 0, "answer_seconds": 5, "ai_count": 9, "theme": "  学校\n生活  ", "learn": False})
    s = room.settings
    assert (s.rounds, s.odai_per_round, s.answer_seconds, s.ai_count) == (10, 1, 20, 5)
    assert s.theme == "学校 生活" and s.learn is False
    with pytest.raises(GameError):
        room.update_settings({"model": "gpt"})
    with pytest.raises(GameError):
        room.update_settings({"rounds": "たくさん"})


# ---------------------------------------------------------------- 進行


def test_full_game_find_ai(make_room, clock):
    room, players = make_room(rounds=2, odai_per_round=2)
    assert start(room) == 4
    assert room.mode == MODE_FIND_AI and len(room.ais) == 1
    assert room.phase == PHASE_ANSWERING
    for rnd_no in (1, 2):
        aliases = room.current_round.aliases
        assert len(set(aliases.values())) == 4  # 人間 3 + AI 1 に別々の仮名
        for odai_no in (1, 2):
            assert room.current_odai.text == ODAI[(rnd_no - 1) * 2 + odai_no - 1]
            answer_all(room, players)
            assert room.phase == PHASE_REVEAL
            room.advance()
        assert room.phase == PHASE_VOTING
        ai = ai_ids(room)[0]
        room.vote(players[0], alias_key(room, ai))  # 正解
        room.vote(players[1], alias_key(room, players[2].id))  # はずれ（じろうに 1 点）
        room.vote(players[2], alias_key(room, players[1].id))  # はずれ（はなこに 1 点）
        assert room.phase == PHASE_ROUND_RESULT
        assert room.current_round.points == {players[0].id: 3, players[1].id: 1, players[2].id: 1}
        room.advance()
    assert room.phase == PHASE_FINAL
    assert room.scores == {players[0].id: 6, players[1].id: 2, players[2].id: 2}
    assert room.winners() == [players[0].id]
    ranking = room.ranking()
    assert [r["rank"] for r in ranking] == [1, 2, 2]


def test_find_human_with_two_players_and_three_ais(make_room):
    room, players = make_room(names=("a", "b"), rounds=1, odai_per_round=1, ai_count=3)
    start(room)
    assert room.mode == MODE_FIND_HUMAN
    assert len(room.ais) == 3
    assert len({p.persona for p in room.ais}) == 3  # 人柄はばらばら
    answer_all(room, players)
    room.advance()
    a, b = players
    room.vote(a, alias_key(room, b.id))  # 人間を当てた: a +3、b は票をもらって +1
    room.vote(b, alias_key(room, ai_ids(room)[0]))  # AI を人間だと思った: 点なし
    assert room.current_round.points == {a.id: 3, b.id: 1}
    assert room.current_round.correct == {a.id: True, b.id: False}


def test_ai_personas_have_enough_variety_and_no_college_student():
    from magireogiri.game import AI_PERSONAS, SETTING_LIMITS

    assert len(set(AI_PERSONAS)) >= SETTING_LIMITS["ai_count"][1]  # AI 5 人でも全員ちがう人柄
    assert not any("大学生" in p for p in AI_PERSONAS)


def test_cannot_vote_for_self_or_unknown(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    answer_all(room, players)
    room.advance()
    with pytest.raises(GameError):
        room.vote(players[0], alias_key(room, players[0].id))
    with pytest.raises(GameError):
        room.vote(players[0], "999")
    room.vote(players[0], alias_key(room, players[1].id))
    room.vote(players[0], alias_key(room, ai_ids(room)[0]))  # 締め切り前なら変えられる
    assert room.current_round.votes[players[0].id] == ai_ids(room)[0]


def test_close_votes_counts_only_votes_cast(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    answer_all(room, players)
    room.advance()
    room.vote(players[0], alias_key(room, ai_ids(room)[0]))
    room.close_votes()
    assert room.current_round.points == {players[0].id: 3, players[1].id: 0, players[2].id: 0}


def test_answers_wait_for_ai(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    request = room.take_ai_request()
    assert request["odai"] == ODAI[0]
    for p in players:
        room.submit_answer(p, "できた")
    assert room.phase == PHASE_ANSWERING  # AI の回答がまだ
    assert room.provide_ai_answers(request["round"], request["index"], {ai_ids(room)[0]: "AIのこたえ"})
    assert room.phase == PHASE_REVEAL


def test_timeout_fills_blank_answers(make_room, clock):
    room, players = make_room(rounds=1, odai_per_round=1, answer_seconds=30)
    start(room)
    request = room.take_ai_request()
    room.submit_answer(players[0], "はやい")
    room.provide_ai_answers(request["round"], request["index"], {ai_ids(room)[0]: "AI"})
    clock.advance(31)
    assert room.tick()
    assert room.phase == PHASE_REVEAL
    answers = room.current_odai.answers
    assert answers[players[1].id].timed_out and answers[players[1].id].text == ""
    with pytest.raises(GameError):
        room.submit_answer(players[1], "おそい")


def test_timeout_still_waits_for_ai(make_room, clock):
    room, players = make_room(rounds=1, odai_per_round=1, answer_seconds=30)
    start(room)
    request = room.take_ai_request()
    clock.advance(40)
    room.tick()
    assert room.phase == PHASE_ANSWERING
    assert room.view()["odai"]["waiting_ai"] is True
    room.provide_ai_answers(request["round"], request["index"], {ai_ids(room)[0]: "AI"})
    assert room.phase == PHASE_REVEAL


def test_close_answers_early(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    request = room.take_ai_request()
    room.submit_answer(players[0], "ひとつ")
    room.close_answers()
    assert room.phase == PHASE_ANSWERING  # AI を待つ
    room.provide_ai_answers(request["round"], request["index"], {ai_ids(room)[0]: "AI"})
    assert room.phase == PHASE_REVEAL


def test_late_ai_answers_are_ignored(make_room):
    room, players = make_room(rounds=1, odai_per_round=2)
    start(room)
    first = answer_all(room, players)
    room.advance()
    assert not room.provide_ai_answers(first["round"], first["index"], {ai_ids(room)[0]: "古い"})


def test_ai_submission_looks_human_paced(make_room, clock):
    room, players = make_room(rounds=1, odai_per_round=1, answer_seconds=100)
    start(room)
    request = room.take_ai_request()
    room.provide_ai_answers(request["round"], request["index"], {ai_ids(room)[0]: "AI"})
    odai = room.current_odai
    assert room.submitted_count(odai) == 0  # 用意できてもすぐには「回答済み」に見せない
    clock.advance(61)
    room.tick()
    assert room.submitted_count(odai) == 1
    room.submit_answer(players[0], "a")
    assert room.submitted_count(odai) == 2


def test_same_game_examples_for_ai(make_room):
    room, players = make_room(rounds=1, odai_per_round=2)
    start(room)
    answer_all(room, players, prefix="人の")
    room.advance()
    request = room.take_ai_request()
    assert request["context"] == [{"odai": ODAI[0], "answers": ["人の0", "人の1", "人の2"]}]


def test_odai_shortage(make_room):
    room, _ = make_room(rounds=2, odai_per_round=2)
    room.start()
    with pytest.raises(ValueError):
        room.provide_odai(["ひとつ"], "claude")
    assert room.phase == PHASE_PREPARING


# ---------------------------------------------------------------- 秘密が漏れないこと


def test_views_do_not_reveal_identities_before_result(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    answer_all(room, players)
    for viewer in (None, players[0]):
        text = json.dumps(room.view(viewer), ensure_ascii=False)
        assert "is_ai" not in text and '"AI"' not in text
        assert "ai1" not in text
        for p in players:
            assert p.token not in text
    room.advance()
    text = json.dumps(room.view(players[1]), ensure_ascii=False)
    assert "is_ai" not in text and "ai1" not in text
    my_view = room.view(players[1])
    assert my_view["me"]["alias"]["key"] == alias_key(room, players[1].id)


def test_review_after_result_shows_all_answers_with_identities(make_room):
    room, players = make_room(rounds=2, odai_per_round=2)
    start(room)
    for _ in range(2):
        answer_all(room, players)
        room.advance()
    assert "review" not in room.view(players[0])  # 投票中はまだ見せない
    room.close_votes()
    review = room.view(players[0])["review"]
    assert [r["round"] for r in review] == [1]
    assert [o["text"] for o in review[0]["odai"]] == ODAI[:2]
    answers = review[0]["odai"][0]["answers"]
    assert len(answers) == 4 and sum(a["is_ai"] for a in answers) == 1
    mine = [a for a in answers if a["mine"]]
    assert len(mine) == 1 and mine[0]["name"] == players[0].name and mine[0]["text"] == "こたえ0"
    assert not any(a["mine"] for a in room.view(None, host=True)["review"][0]["odai"][0]["answers"])

    room.advance()  # ラウンド 2 の回答中は、終わったラウンドの答えも出さない
    assert "review" not in room.view(players[0])
    for _ in range(2):
        answer_all(room, players)
        room.advance()
    room.close_votes()
    room.advance()
    assert room.phase == PHASE_FINAL
    assert [r["round"] for r in room.view(players[0])["review"]] == [2, 1]  # 最終結果では全ラウンド（新しい順）


def test_result_view_reveals(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    answer_all(room, players)
    room.advance()
    room.close_votes()
    result = room.view()["result"]
    assert sum(1 for r in result["reveal"] if r["is_ai"]) == 1
    assert {r["name"] for r in result["reveal"] if not r["is_ai"]} == {p.name for p in players}


def test_control_rights(make_room):
    room, players = make_room()
    assert room.view(players[0])["can_control"] is True
    assert room.view(players[1])["can_control"] is False
    assert room.view(None, host=True)["can_control"] is True


# ---------------------------------------------------------------- 記録と終わり方


def test_log_has_everything_after_game(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    answer_all(room, players)
    room.advance()
    room.vote(players[0], alias_key(room, ai_ids(room)[0]))
    room.close_votes()
    room.advance()
    log = room.to_log()
    assert log["status"] == "finished"
    assert [p["kind"] for p in log["participants"]] == ["human", "human", "human", "ai"]
    odai = log["rounds"][0]["odai"][0]
    assert odai["text"] == ODAI[0]
    assert sorted(a["text"] for a in odai["answers"]) == sorted(["こたえ0", "こたえ1", "こたえ2", "機械のこたえ0"])
    assert log["rounds"][0]["votes"] == [{"voter": players[0].id, "target": "ai1"}]
    assert log["winners"] == [players[0].id]
    for p in players:
        assert p.token not in json.dumps(log, ensure_ascii=False)


def test_abort_returns_log_and_goes_back_to_lobby(make_room):
    room, players = make_room(rounds=2, odai_per_round=1)
    start(room)
    answer_all(room, players)
    log = room.abort()
    assert log["status"] == "aborted"
    assert len(log["rounds"][0]["odai"]) == 1
    assert room.phase == PHASE_LOBBY
    assert room.ais == [] and len(room.humans) == 3
    room.start()  # 同じメンバーでまた始められる


def test_back_to_lobby_only_after_final(make_room):
    room, players = make_room(rounds=1, odai_per_round=1)
    start(room)
    with pytest.raises(GameError):
        room.back_to_lobby()


def test_cannot_join_or_leave_during_game(make_room):
    room, players = make_room()
    start(room)
    with pytest.raises(GameError):
        room.join("おくれた")
    with pytest.raises(GameError):
        room.remove(players[1].id)


def test_clean_text():
    assert clean_text("  あ\x00い\n\nう\tえ  ", 10) == "あい う え"
    assert clean_text(None, 10) == ""
    assert clean_text("あいうえお", 3) == "あいう"
