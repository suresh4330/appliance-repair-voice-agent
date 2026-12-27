"""How the agent reaches the customer. A real phone line would be a third class here."""

from collections.abc import Callable
from typing import Protocol


class Channel(Protocol):
    def dial(self, attempt: int) -> bool:
        """Call the customer. True if they pick up."""

    def ask(self, text: str, turn: int) -> str | None:
        """Say something and wait for the reply. None means silence."""

    def say(self, text: str) -> None:
        """Say something without waiting for a reply."""


class ScriptedChannel:
    """A mock customer. The turn number picks the reply, so a resumed call continues at the right line."""

    def __init__(self, replies: list[str], answers: bool = True, show: Callable[[str], None] = print):
        self._replies, self._answers, self._show = replies, answers, show

    def dial(self, attempt: int) -> bool:
        self._show(f"  (attempt {attempt}: {'answered' if self._answers else 'no answer'})")
        return self._answers

    def ask(self, text: str, turn: int) -> str | None:
        self.say(text)
        reply = self._replies[turn] if turn < len(self._replies) else None
        self._show(f"  Customer: {reply or '(silence)'}")
        return reply

    def say(self, text: str) -> None:
        self._show(f"  Agent:    {text}")


class TypedChannel:
    """A person types as the customer. An empty line means silence."""

    def dial(self, attempt: int) -> bool:
        return input("The phone is ringing. Pick up? [Y/n] ").strip().lower() != "n"

    def ask(self, text: str, turn: int) -> str | None:
        self.say(text)
        return input("  You:      ").strip() or None

    def say(self, text: str) -> None:
        print(f"  Agent:    {text}")


# For a call that is given up: there is no customer on the line any more.
NO_LINE = ScriptedChannel([], answers=False, show=lambda line: None)
