from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from easyverein import AuthenticationError, Client, key_file

from .fake_api import Answer, Call, FakeApi, page

EXPIRING = {"token_refresh_needed": "True"}


class Server:
    def __init__(self) -> None:
        self.valid_key = "old"
        self.exchanges = 0
        self.lock = threading.Lock()

    def answer(self, call: Call, _index: int = 0) -> Answer:
        with self.lock:
            if call.key != self.valid_key:
                return Answer(401, body={"detail": "expired"})
            if call.path != "refresh-token":
                return Answer(
                    body={"next": None, "results": []}, headers=EXPIRING if call.key == "old" else {}
                )
            self.exchanges += 1
            self.valid_key = "new"
        time.sleep(0.03)
        return Answer(body={"Bearer": "new"})


class MemoryStore:
    def __init__(self, stored: str, update: Callable[[MemoryStore, Callable[[str], str]], None]) -> None:
        self.stored = stored
        self._update = update

    def load(self) -> str:
        return self.stored

    def update(self, exchange: Callable[[str], str]) -> None:
        self._update(self, exchange)


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    key = tmp_path / "my.key"
    key.write_text("old\n")
    key.chmod(0o640)
    return key


def failing_store(stored: str = "old") -> MemoryStore:
    def update(store: MemoryStore, exchange: Callable[[str], str]) -> None:
        exchange(store.stored)
        raise OSError("the database is gone")

    return MemoryStore(stored, update)


def test_saves_the_new_key_and_uses_it_for_the_next_request(server: Server, path: Path) -> None:
    api = FakeApi(server.answer)
    client = api.client(key_store=key_file(path))

    client.list("member")
    client.list("member")

    assert [call.key for call in api.calls] == ["old", "old", "new"]
    assert path.read_text() == "new"
    assert client.get_api_key() == "new"
    assert path.stat().st_mode & 0o777 == 0o640
    assert sorted(os.listdir(path.parent)) == ["my.key"]


def test_renews_only_once_for_many_requests_and_several_programs(server: Server, path: Path) -> None:
    api = FakeApi(server.answer)
    clients = [api.client(key_store=key_file(path)) for _ in range(4)]

    with ThreadPoolExecutor(max_workers=20) as pool:
        for future in [pool.submit(client.list, "member") for client in clients for _ in range(5)]:
            assert future.result() == []

    assert server.exchanges == 1
    assert path.read_text() == "new"


def test_continues_with_a_key_that_another_program_has_renewed(server: Server, path: Path) -> None:
    api = FakeApi(server.answer)
    client = api.client(key_store=key_file(path))
    assert client.get_api_key() == "old"
    server.valid_key = "new"
    path.write_text("new")

    assert client.list("member") == []
    assert server.exchanges == 0


def test_removes_a_lock_that_a_crashed_program_has_left_behind(server: Server, path: Path) -> None:
    lock = path.with_name("my.key.lock")
    lock.write_text("")
    old = time.time() - 11 * 60
    os.utime(lock, (old, old))

    FakeApi(server.answer).client(key_store=key_file(path)).list("member")

    assert path.read_text() == "new"
    assert not lock.exists()


def test_keeps_the_answer_and_the_old_key_when_the_renewal_fails(server: Server, path: Path) -> None:
    api = FakeApi(
        lambda call, index: Answer(500, body={}) if call.path == "refresh-token" else server.answer(call)
    )
    warnings: list[str] = []

    assert api.client(key_store=key_file(path), on_warning=warnings.append).list("member") == []
    assert path.read_text() == "old\n"
    assert len(warnings) == 1 and "could not be renewed" in warnings[0]


def test_keeps_working_and_warns_without_the_key_when_it_cannot_be_saved(server: Server) -> None:
    warnings: list[str] = []
    client = FakeApi(server.answer).client(key_store=failing_store(), on_warning=warnings.append)

    client.list("member")
    client.list("member")

    assert client.get_api_key() == "new"
    assert any("could not be saved" in warning and "the database is gone" in warning for warning in warnings)
    assert "new" not in " ".join(warnings).replace("renewed", "").replace("new one", "")


def test_saves_the_new_key_with_the_next_request_when_saving_failed_once(server: Server) -> None:
    failures = [1]

    def update(store: MemoryStore, exchange: Callable[[str], str]) -> None:
        key = exchange(store.stored)
        if failures[0] > 0:
            failures[0] -= 1
            raise OSError("the database is gone")
        store.stored = key

    store = MemoryStore("old", update)
    client = FakeApi(server.answer).client(key_store=store, on_warning=lambda _message: None)

    client.list("member")
    assert store.stored == "old"
    client.list("member")

    assert store.stored == "new"
    assert server.exchanges == 1


def test_never_gives_up_an_unsaved_key_because_of_a_rejected_request(server: Server) -> None:
    reject = [False]
    api = FakeApi(
        lambda call, index: Answer(401, body={}) if reject[0] and call.path == "task" else server.answer(call)
    )
    client = api.client(key_store=failing_store(), on_warning=lambda _message: None)
    client.list("member")
    reject[0] = True

    with pytest.raises(AuthenticationError):
        client.list("task")
    assert client.get_api_key() == "new"


def test_finds_the_new_key_when_a_program_crashed_before_replacing_the_file(
    server: Server, path: Path
) -> None:
    server.valid_key = "new"
    path.with_name("my.key.tmp").write_text("new")

    assert FakeApi(server.answer).client(key_store=key_file(path)).list("member") == []
    assert path.read_text() == "new"
    assert sorted(os.listdir(path.parent)) == ["my.key"]


def test_updates_the_file_behind_a_symbolic_link(server: Server, path: Path) -> None:
    link = path.with_name("link.key")
    link.symlink_to(path)

    FakeApi(server.answer).client(key_store=key_file(link)).list("member")

    assert link.is_symlink()
    assert path.read_text() == "new"


def test_never_renews_a_fixed_key_but_warns_once(server: Server) -> None:
    warnings: list[str] = []
    client = FakeApi(server.answer).client(api_key="old", on_warning=warnings.append)

    client.list("member")
    client.list("member")

    assert server.exchanges == 0
    assert len(warnings) == 1 and "key_store" in warnings[0]


def test_reports_a_key_that_is_wrong(server: Server) -> None:
    with pytest.raises(AuthenticationError, match="401: expired"):
        FakeApi(server.answer).client(api_key="wrong").list("member")


@pytest.mark.parametrize("key", ["", "two words", "line\nbreak"])
def test_never_accepts_or_shows_a_malformed_key(key: str, tmp_path: Path) -> None:
    store = tmp_path / "bad.key"
    store.write_text(key or " ")
    client = FakeApi(lambda call, index: page([])).client(key_store=key_file(store))

    with pytest.raises(ValueError) as caught:
        client.list("member")
    assert key.strip() == "" or key not in str(caught.value)


def test_needs_exactly_one_source_for_the_key(path: Path) -> None:
    with pytest.raises(TypeError, match="either api_key or key_store"):
        Client()
    with pytest.raises(TypeError, match="either api_key or key_store"):
        Client(api_key="key", key_store=key_file(path))
