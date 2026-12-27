"""LangSmith tracing. Off unless a command is given --trace.

Phone numbers and local file paths are removed before anything is sent. A failed run
includes a traceback, and its file paths would show the name of this computer's user.
"""

import os
from contextlib import contextmanager
from pathlib import Path

# LangChain would also switch tracing on by itself from these variables, without our masking.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGSMITH_TRACING_V2"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from langchain_core.tracers.context import tracing_v2_enabled
from langsmith import Client
from langsmith.anonymizer import create_anonymizer

from repair_agent import config
from repair_agent.logs import mask_phones


def clean(text: str) -> str:
    text = text.replace(str(config.ROOT), ".").replace(str(Path.home()), "~")
    return mask_phones(text)


@contextmanager
def tracing(enabled: bool):
    if not enabled:
        yield
        return
    client = Client(anonymizer=create_anonymizer(clean))
    try:
        with tracing_v2_enabled(project_name=config.LANGSMITH_PROJECT, client=client):
            yield
    finally:
        client.flush()
