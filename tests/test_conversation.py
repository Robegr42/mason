import json
import os
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch


@contextmanager
def chat_server():
    """Minimal streaming Chat Completions endpoint, confined to loopback."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, payload))
            if self.path.startswith("/redirect/"):
                self.send_response(307)
                self.send_header("Location", "/v1/chat/completions")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            event = {"id": "test", "object": "chat.completion.chunk", "model": "test",
                     "created": 1, "choices": [{"index": 0, "delta": {"content": "hola"},
                                                "finish_reason": "stop"}]}
            self.wfile.write(f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        config = {name: {"base_url": f"{base}/{name}", "model": "test"}
                  for name in ("v1", "redirect")}
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, MASON_CHAT_PROFILES=json.dumps(config)):
                os.environ.pop("MASON_CHAT_V1_API_KEY", None)
                os.environ.pop("MASON_CHAT_REDIRECT_API_KEY", None)
                yield calls
        finally:
            server.shutdown()
            thread.join()



class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_isolated_lingo_history_and_literal_system(self):
        from mason.conversation import create_conversation
        system = 'Usa {"sí": true} y {name}'
        first, second = [create_conversation(None, system, emit=lambda _: None) for _ in range(2)]
        self.assertEqual(first.system_prompt, system)
        await first.chat("uno")
        await first.chat("dos")
        self.assertEqual([m.role for m in first.messages], ["user", "assistant"] * 2)
        self.assertFalse(second.messages)

    def test_no_silent_system_drop(self):
        from mason.constitution.providers.render import render_chat
        tokenizer = Mock()
        tokenizer.apply_chat_template.return_value = "solo consulta"
        with self.assertRaises(ValueError):
            render_chat(tokenizer, [{"role": "system", "content": "regla fija"}])

    def test_api_cli_requires_opt_in_and_never_follows_redirects(self):
        from typer.testing import CliRunner
        from mason.cli import app

        runner = CliRunner()
        with chat_server() as calls:
            result = runner.invoke(app, ["chat", "api:v1", "prueba"])
            self.assertNotEqual(result.exit_code, 0)
            self.assertFalse(calls)
            result = runner.invoke(app, ["chat", "api:v1", "prueba", "--allow-api",
                                         "--system", "Regla {A}", "--max-new-tokens", "7"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn("hola", result.output)
            path, payload = calls[0]
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(payload["max_tokens"], 7)
            self.assertEqual(payload["messages"], [{"role": "system", "content": "Regla {A}"},
                                                   {"role": "user", "content": "prueba"}])
            result = runner.invoke(app, ["chat", "api:redirect", "prueba", "--allow-api"])
            self.assertNotEqual(result.exit_code, 0)
            self.assertEqual(len(calls), 2)

    def test_profile_validation_and_local_isolation(self):
        from mason.chat_profiles import select_profile
        with patch.dict(os.environ):
            os.environ.pop("MASON_CHAT_TEST_API_KEY", None)
            for url in ("http://example.org/v1", "https://example.org/v1?x=1",
                        "https://user@example.org/v1", "file:///model"):
                os.environ["MASON_CHAT_PROFILES"] = json.dumps({"test": {"base_url": url, "model": "m"}})
                self.assertIsNone(select_profile("model", False))
                with self.assertRaisesRegex(ValueError, "Configuración"):
                    select_profile("api:test", True)
            os.environ["MASON_CHAT_PROFILES"] = '{"test":{"base_url":"https://example.org/v1","model":"m"}}'
            with self.assertRaisesRegex(ValueError, "MASON_CHAT_TEST_API_KEY"):
                select_profile("api:test", True)

    def test_api_release_checks_exact_and_latest_source_permissions(self):
        from mason.chat_profiles import ChatProfile
        from tests.constitution.test_providers import make_source

        original = make_source()
        denied = make_source(allow_remote_processing=False)
        revoked = make_source(source_revision="srev-2", allow_remote_processing=False)
        release = Mock(project_id=original.project_id, digest_sha256="a" * 64,
                       snapshot={"sources": [original.to_dict()]})
        api = ChatProfile("test", "https://example.org/v1", "test", (release.digest_sha256,))
        store = Mock()
        store.list_sources.return_value = (original,)
        api.authorize_release(store, release)
        for revisions in ((), (denied,), (original, revoked), (make_source(source_revision="srev-2"),)):
            store.list_sources.return_value = revisions
            with self.assertRaisesRegex(ValueError, "procesamiento remoto"):
                api.authorize_release(store, release)
