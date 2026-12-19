import unittest
from unittest.mock import MagicMock, patch

from app.utils import ai_client


class QueryLlmStreamTests(unittest.TestCase):
    """app/utils/ai_client.py::query_llm_stream"""

    def setUp(self):
        key = patch.object(ai_client.settings, "AI_X_API_KEY", "test-key")
        key.start()
        self.addCleanup(key.stop)

    def _stream(self, lines):
        response = MagicMock()
        response.iter_lines.return_value = lines
        stream = MagicMock()
        stream.__enter__.return_value = response

        return stream, response

    def test_posts_the_prompt_and_yields_tokens(self):
        stream, response = self._stream(
            [
                'data: {"token": "first"}',
                'data: {"token": " second"}',
                "data: [DONE]",
                "data: {\"token\": \"ignored\"}",
            ]
        )

        with patch.object(ai_client.httpx, "stream", return_value=stream) as request:
            chunks = list(ai_client.query_llm_stream("be brief", "hi", server_id=3))

        self.assertEqual(chunks, ["first", " second"])
        request.assert_called_once_with(
            "POST",
            "https://fumllm.um.ac.ir/llm/query_stream",
            json={"query": "hi", "system_prompt": "be brief", "server_id": 3},
            headers={"X-API-Key": "test-key"},
            timeout=ai_client.LLM_TIMEOUT_SECONDS,
        )
        response.raise_for_status.assert_called_once_with()

    def test_defaults_server_id_to_llm_server_id(self):
        stream, _ = self._stream(["data: [DONE]"])

        with patch.object(ai_client.httpx, "stream", return_value=stream) as request:
            list(ai_client.query_llm_stream("be brief", "hi"))

        self.assertEqual(
            request.call_args.kwargs["json"]["server_id"], ai_client.LLM_SERVER_ID
        )

    def test_accepts_other_payload_keys_and_plain_lines(self):
        stream, _ = self._stream(
            [
                'data: {"text": "from text"}',
                'data: {"response": "from response"}',
                "data: not json",
                "data: {\"token\": \"\"}",
            ]
        )

        with patch.object(ai_client.httpx, "stream", return_value=stream):
            chunks = list(ai_client.query_llm_stream("be brief", "hi"))

        self.assertEqual(chunks, ["from text", "from response", "not json"])

    def test_missing_api_key_raises_without_a_request(self):
        with patch.object(ai_client.settings, "AI_X_API_KEY", None), patch.object(
            ai_client.httpx, "stream"
        ) as stream:
            with self.assertRaises(ValueError):
                list(ai_client.query_llm_stream("be brief", "hi"))

        stream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
