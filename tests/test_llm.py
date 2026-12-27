import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from livecopilot.config import LLMSettings
from livecopilot.llm import LLMClient, LLMError, parse_chunk
from livecopilot.prompts import AnswerContext


class _Handler(BaseHTTPRequestHandler):
    received = []
    status = 200
    chunks = ["你好", "，", "世界"]

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).received.append({"path": self.path, "headers": dict(self.headers), "body": body})
        if type(self).status >= 400:
            self.send_response(type(self).status)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"bad key"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for c in type(self).chunks:
            obj = {"choices": [{"delta": {"content": c}}]}
            self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _client(httpd):
    port = httpd.server_address[1]
    return LLMClient(
        LLMSettings(
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key="sk-test",
            model="test-model",
            timeout_s=5,
            connect_timeout_s=2,
        )
    )


def test_parse_chunk_variants():
    assert parse_chunk("[DONE]") is None
    assert parse_chunk('{"choices":[{"delta":{"content":"abc"}}]}') == "abc"
    assert parse_chunk('{"choices":[{"message":{"content":"final"}}]}') == "final"
    assert parse_chunk('{"choices":[{"delta":{"reasoning_content":"x"}}]}') is None
    with pytest.raises(LLMError):
        parse_chunk('{"error":{"message":"boom"}}')


def test_stream_chat_success(server):
    _Handler.status = 200
    _Handler.received.clear()
    client = _client(server)
    msgs = [{"role": "user", "content": "hi"}]
    out = "".join(client.stream_chat(msgs))
    assert out == "你好，世界"
    assert _Handler.received[-1]["path"] == "/v1/chat/completions"
    assert _Handler.received[-1]["headers"]["Authorization"] == "Bearer sk-test"
    assert _Handler.received[-1]["body"]["stream"] is True
    assert _Handler.received[-1]["body"]["model"] == "test-model"


def test_stream_answer_uses_prompt(server):
    _Handler.status = 200
    _Handler.received.clear()
    ctx = AnswerContext(question="请介绍你的项目", resume_text="项目A")
    out = "".join(_client(server).stream_answer(ctx))
    assert out == "你好，世界"
    user_msg = _Handler.received[-1]["body"]["messages"][-1]["content"]
    assert "请介绍你的项目" in user_msg
    assert "项目A" in user_msg


def test_stream_error_raises(server):
    _Handler.status = 401
    with pytest.raises(LLMError) as ei:
        list(_client(server).stream_chat([{"role": "user", "content": "hi"}]))
    assert "401" in str(ei.value)


def test_cancellation(server):
    _Handler.status = 200
    cancel = threading.Event()
    cancel.set()
    out = "".join(_client(server).stream_chat([{"role": "user", "content": "hi"}], cancel_event=cancel))
    assert out == ""
