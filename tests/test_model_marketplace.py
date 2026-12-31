"""Tests for model_marketplace — validation, catalog, and helpers."""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from services.axon_brain.model_marketplace import (
    DEFAULT_CATALOG,
    ModelMarketplaceService,
    _http_get,
    _http_post,
    _validate_model_name,
)


class TestValidateModelName:
    def test_valid_names(self):
        assert _validate_model_name("llama3.2:3b") is True
        assert _validate_model_name("mistral:7b") is True
        assert _validate_model_name("nomic-embed-text") is True
        assert _validate_model_name("qwen2.5:7b") is True

    def test_invalid_names(self):
        assert _validate_model_name("") is False
        assert _validate_model_name(None) is False
        assert _validate_model_name(123) is False
        assert _validate_model_name("a" * 300) is False
        assert _validate_model_name("../etc/passwd") is False
        assert _validate_model_name("model;rm -rf /") is False

    def test_edge_cases(self):
        assert _validate_model_name("a") is True
        assert _validate_model_name("model/name:tag") is True


class TestDefaultCatalog:
    def test_catalog_is_non_empty(self):
        assert len(DEFAULT_CATALOG) > 0

    def test_catalog_entries_have_required_keys(self):
        for model in DEFAULT_CATALOG:
            assert "name" in model
            assert "family" in model
            assert "description" in model
            assert "use_case" in model

    def test_catalog_has_embedding_model(self):
        names = [m["name"] for m in DEFAULT_CATALOG]
        assert "nomic-embed-text" in names

    def test_use_cases_are_valid(self):
        valid_use_cases = {"speed", "general", "code", "embedding"}
        for model in DEFAULT_CATALOG:
            assert model["use_case"] in valid_use_cases


class TestHttpHelpers:
    def test_http_get_success(self):
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_open.return_value = mock_resp
            result = _http_get("http://localhost:11434/api/tags")
        assert result is not None

    def test_http_get_failure(self):
        with patch("urllib.request.urlopen", side_effect=Exception("timeout")):
            result = _http_get("http://localhost:11434/api/tags")
        assert result is None

    def test_http_post_success(self):
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_open.return_value = mock_resp
            result = _http_post("http://localhost:11434/api/pull", {"name": "llama3.2:3b"})
        assert result is not None

    def test_http_post_failure(self):
        with patch("urllib.request.urlopen", side_effect=Exception("refused")):
            result = _http_post("http://localhost:11434/api/pull", {"name": "test"})
        assert result is None

    def test_http_get_refuses_non_http_urls(self):
        # urllib would happily read local files via file://
        with patch("urllib.request.urlopen") as mock_open:
            assert _http_get("file:///etc/passwd") is None
            assert _http_get("ftp://example.com/x") is None
        mock_open.assert_not_called()

    def test_http_post_refuses_non_http_urls(self):
        with patch("urllib.request.urlopen") as mock_open:
            assert _http_post("file:///etc/passwd", {"name": "x"}) is None
        mock_open.assert_not_called()


def test_an_old_saved_catalog_keeps_the_users_models_but_not_the_retired_ones(tmp_path):
    saved = tmp_path / "model_catalog.json"
    saved.write_text('[{"name": "codellama:7b"}, {"name": "my/model:1b"}, "junk"]')
    with patch("services.axon_brain.model_marketplace.CATALOG_FILE", saved):
        names = [m["name"] for m in ModelMarketplaceService._load_catalog(MagicMock())]
    assert names == [*(m["name"] for m in DEFAULT_CATALOG), "my/model:1b"]


def _pull(lines=(), error=None):
    service = MagicMock()
    service._lock = threading.Lock()
    service._downloads = {"m": {"status": "downloading", "progress": 0}}
    service._set_download = lambda *a: ModelMarketplaceService._set_download(service, *a)
    resp = MagicMock()
    resp.__enter__.return_value = [json.dumps(line).encode() for line in lines]
    with (
        patch("urllib.request.urlopen", return_value=resp, side_effect=error),
        patch("services.axon_brain.model_marketplace.GLib") as glib,
    ):
        ModelMarketplaceService._do_pull(service, "m")
    return service._downloads["m"]["status"], glib.idle_add.call_args.args[2]


@pytest.mark.parametrize(
    ("lines", "error", "reason"),
    [
        ([{"status": "pulling"}, {"error": "no space left"}], None, "no space left"),
        ([{"status": "pulling"}], None, "stopped before it finished"),
        ([], ConnectionRefusedError(), "Ollama is not running"),
    ],
)
def test_a_failed_download_says_why(lines, error, reason):
    for status in _pull(lines, error):
        assert status.startswith("error: ") and reason in status


def test_a_finished_download_is_completed():
    assert _pull([{"status": "success"}]) == ("completed", "success")


def test_a_failed_download_can_be_retried():
    service = MagicMock()
    service._lock = threading.Lock()
    service._downloads = {"bad": {"status": "error: x"}, "busy": {"status": "pulling"}}
    with patch("threading.Thread"):
        assert ModelMarketplaceService.PullModel(service, "bad") is True
        assert ModelMarketplaceService.PullModel(service, "busy") is False
