import random

import pytest

from magireogiri.game import GameRoom


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_room(clock):
    def factory(names=("たろう", "はなこ", "じろう"), **settings):
        room = GameRoom(rng=random.Random(7), clock=clock)
        players = [room.join(name) for name in names]
        if settings:
            room.update_settings(settings)
        return room, players

    return factory


def ai_ids(room):
    return [p.id for p in room.ais]


def answer_all(room, players, prefix="こたえ"):
    request = room.take_ai_request()
    for i, p in enumerate(players):
        room.submit_answer(p, f"{prefix}{i}")
    if request:
        room.provide_ai_answers(
            request["round"], request["index"], {pid: f"機械のこたえ{n}" for n, (pid, _) in enumerate(request["ais"])}
        )
    return request


def alias_key(room, pid):
    return str(room.current_round.aliases[pid])
