"""A worker in its own process, with the fake model. It stops answering in the middle of a call.

The crash test starts this file, waits until the call hangs, and kills the process.
"""

import sys
import threading
import time

import tests.conftest  # noqa: F401  turns off keys and tracing before the project is imported
from repair_agent.app import open_app
from repair_agent.worker import run_worker
from tests.fakes import FakeFaq, FakeModel


class HangsAt:
    def __init__(self, replies: list[str], turn: int):
        self._replies, self._turn = replies, turn

    def dial(self, attempt: int) -> bool:
        return True

    def say(self, text: str) -> None:
        pass

    def ask(self, text: str, turn: int) -> str:
        if turn == self._turn:
            print("HANGING", flush=True)
            time.sleep(60)
        return self._replies[turn]


if __name__ == "__main__":
    postgres_url, turn, *replies = sys.argv[1:]
    app = open_app(FakeModel(), FakeFaq(), postgres_url=postgres_url, mongo_db="repair_test")
    run_worker(app, lambda call: HangsAt(replies, int(turn)), threading.Event())
