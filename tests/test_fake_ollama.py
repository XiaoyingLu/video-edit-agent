"""The fake Ollama server, used through the app's own client."""

import threading
import time

import pytest

from tests.fake_ollama import FakeOllama
from video_edit_agent.editing.ollama_client import ModelClientError, OllamaClient

SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string", "maxLength": 200},
        "objects": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "mood": {"type": "string", "enum": ["serene", "tense"]},
    },
    "required": ["description", "objects", "confidence", "mood"],
}
QUESTION = [{"role": "user", "content": "What is this?"}]


@pytest.fixture
def ollama():
    with FakeOllama() as server:
        yield server


def ask(ollama: FakeOllama, model: str = "any-model", **options) -> dict:
    client = OllamaClient(base_url=ollama.url, max_retries=0)
    return client.chat_json(model, QUESTION, SCHEMA, **options)


def test_answers_with_the_requested_structure(ollama) -> None:
    assert ask(ollama) == {
        "description": "Fake answer",
        "objects": [],
        "confidence": 0.5,
        "mood": "serene",
    }
    path, payload = ollama.requests[0]
    assert path == "/api/chat"
    assert payload["messages"] == QUESTION


def test_accepts_a_request_to_unload_a_model(ollama) -> None:
    OllamaClient(base_url=ollama.url, max_retries=0).generate("any-model", keep_alive=0)
    assert ollama.requests[0][0] == "/api/generate"


def test_can_be_slow(ollama) -> None:
    ollama.delay_seconds = 5
    with pytest.raises(ModelClientError, match="timed out"):
        ask(ollama, timeout_seconds=0.2)


def test_can_be_stopped_and_started_again_at_the_same_address(ollama) -> None:
    ollama.stop()
    with pytest.raises(ModelClientError, match="Could not reach Ollama"):
        ask(ollama)
    ollama.start()
    assert ask(ollama)["description"] == "Fake answer"


def test_stopping_drops_a_request_in_progress(ollama) -> None:
    ollama.delay_seconds = 30

    def stop_once_asked() -> None:
        while not ollama.requests:
            time.sleep(0.01)
        ollama.stop()

    threading.Thread(target=stop_once_asked, daemon=True).start()
    with pytest.raises(ModelClientError, match="Could not reach Ollama"):
        ask(ollama, timeout_seconds=10)


def test_can_be_missing_a_model(ollama) -> None:
    ollama.missing_models.add("not-pulled")
    with pytest.raises(ModelClientError, match="model 'not-pulled' not found") as error:
        ask(ollama, model="not-pulled")
    assert error.value.status_code == 404
    assert ask(ollama, model="pulled")["description"] == "Fake answer"


def test_can_give_a_bad_answer(ollama) -> None:
    ollama.answer = "I would rather not."
    with pytest.raises(ModelClientError, match="invalid structured chat response"):
        ask(ollama)
