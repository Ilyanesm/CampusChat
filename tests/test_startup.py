from unittest.mock import patch

from app.bot import local_ai, ollama_start


def test_running_server_never_relaunched():
    for state in ("ready", "missing_model"):
        with (
            patch.object(local_ai, "model_state", return_value=state),
            patch.object(ollama_start, "find_ollama") as find,
        ):
            assert ollama_start.connect(local_ai.MODEL_NAME) == state
            find.assert_not_called()


def test_server_is_started_when_needed():
    with (
        patch.object(local_ai, "model_state", side_effect=["unavailable", "unavailable", "ready"]),
        patch.object(ollama_start, "find_ollama", return_value="ollama.exe"),
        patch.object(ollama_start.subprocess, "Popen") as run,
        patch.object(ollama_start, "sleep"),
    ):
        run.return_value.poll.return_value = None
        assert ollama_start.connect(local_ai.MODEL_NAME) == "ready"
        assert run.call_count == 1
        assert run.call_args.args[0] == ["ollama.exe", "serve"]
        assert run.call_args.kwargs["env"]["OLLAMA_HOST"] == local_ai.endpoint()


def test_no_executable():
    with (
        patch.object(local_ai, "model_state", return_value="unavailable"),
        patch.object(ollama_start, "find_ollama", return_value=None),
    ):
        assert ollama_start.connect(local_ai.MODEL_NAME) == "unavailable"


def test_local_ports_only():
    assert local_ai._local_address("localhost:11001") == ("127.0.0.1", 11001)
    assert local_ai._local_address("http://[::1]:12001") == ("::1", 12001)
    assert local_ai._local_address("https://external.example") == ("127.0.0.1", 11434)
