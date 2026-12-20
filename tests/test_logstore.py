from magireogiri.logstore import LogStore


def log(game_id, status="finished", **extra):
    data = {
        "format": 1,
        "id": game_id,
        "status": status,
        "started_at": 1.0,
        "mode": "find_ai",
        "participants": [{"id": "p1", "name": "たろう", "kind": "human"}, {"id": "ai1", "name": "AI", "kind": "ai"}],
        "rounds": [{"odai": [{"text": "お題", "answers": []}]}],
        "winners": ["p1"],
    }
    data.update(extra)
    return data


def test_save_load_and_list(tmp_path):
    store = LogStore(tmp_path / "logs")
    store.save(log("20261220-100000-aaaaaa"))
    store.save(log("20261220-110000-bbbbbb"))
    assert store.load("20261220-100000-aaaaaa")["id"] == "20261220-100000-aaaaaa"
    rows = store.summaries()
    assert [r["id"] for r in rows] == ["20261220-110000-bbbbbb", "20261220-100000-aaaaaa"]  # 新しい順
    assert rows[0]["players"] == ["たろう"] and rows[0]["ai_count"] == 1 and rows[0]["winners"] == ["たろう"]


def test_game_in_progress_is_hidden(tmp_path):
    store = LogStore(tmp_path)
    store.save(log("20261220-100000-aaaaaa", status="playing"))
    assert store.load("20261220-100000-aaaaaa") is None
    assert store.all_logs() == []
    assert store.load("20261220-100000-aaaaaa", include_playing=True) is not None


def test_close_stale_marks_aborted(tmp_path):
    store = LogStore(tmp_path)
    store.save(log("20261220-100000-aaaaaa", status="playing"))
    assert store.close_stale(now=5.0) == 1
    assert store.load("20261220-100000-aaaaaa")["status"] == "aborted"


def test_bad_ids_and_broken_files(tmp_path):
    store = LogStore(tmp_path)
    assert store.load("../../secret") is None
    assert store.load("20261220-100000-zzzzzz") is None
    (tmp_path / "20261220-100000-cccccc.json").write_text("{broken", encoding="utf-8")
    assert store.all_logs() == []
    assert store.delete("../x") is False


def test_delete(tmp_path):
    store = LogStore(tmp_path)
    store.save(log("20261220-100000-aaaaaa"))
    assert store.delete("20261220-100000-aaaaaa") is True
    assert store.summaries() == []
