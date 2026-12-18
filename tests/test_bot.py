import sys
import types
from unittest.mock import Mock, patch

try:
    __import__("playwright.sync_api")
except ImportError:
    playwright = types.ModuleType("playwright")
    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.sync_playwright = Mock()
    playwright.sync_api = sync_api
    sys.modules["playwright"] = playwright
    sys.modules["playwright.sync_api"] = sync_api

import bot


def test_extract_with_groq_uses_supported_model():
    response = Mock()
    response.json.return_value = {
        "choices": [{"message": {"content": '{"assignment": "A1", "values": {}}'}}]
    }

    with patch.object(bot.requests, "post", return_value=response) as post:
        result = bot.extract_with_groq("<html></html>")

    assert post.call_args.kwargs["json"]["model"] == "openai/gpt-oss-120b"
    assert result == {"assignment": "A1", "values": {}}
