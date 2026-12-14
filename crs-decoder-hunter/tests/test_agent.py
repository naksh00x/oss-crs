import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import format_agent
from agent.format_agent import EventLog, FormatAgent, Settings, extract_code
from agent.llm import Client, LLMError
from agent.sandbox import Rejected

from .test_sandbox import GOOD


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"auth": self.headers.get("Authorization"), "body": body})
                status, payload = fake.replies.pop(0) if fake.replies else (500, {"error": "no more"})
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def answer(text, tokens=100):
    return 200, {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": tokens, "completion_tokens": tokens // 2},
    }


@pytest.fixture
def make_agent(tmp_path):
    servers = []

    def build(replies, rounds=2):
        fake = FakeLLM(replies)
        servers.append(fake)
        settings = Settings(
            corpus=tmp_path / "corpus",
            log_dir=tmp_path / "logs",
            submit_dir=tmp_path / "submit",
            ready_file=tmp_path / "ready",
            bootstrap=60,
            rounds=rounds,
            samples=80,
        )
        client = Client(fake.url, "test-key", "test-model", retries=1)
        return fake, FormatAgent(settings, client, EventLog(settings.log_dir / "agent.jsonl"))

    yield build
    for fake in servers:
        fake.close()


def events(tmp_path):
    lines = (tmp_path / "logs" / "agent.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_extract_code_prefers_the_fenced_block():
    assert extract_code("sure\n```python\ndef generate(rng):\n    return b''\n```\n") == (
        "def generate(rng):\n    return b''\n"
    )
    with pytest.raises(Rejected):
        extract_code("I cannot help with that.")


def test_rejected_then_kept(make_agent, tmp_path):
    unsafe = "```python\nimport os\ndef generate(rng):\n    return os.urandom(8)\n```"
    fake, agent = make_agent([answer(unsafe), answer(f"```python\n{GOOD}```")])
    assert agent.run() == 0

    kinds = [e["event"] for e in events(tmp_path)]
    assert kinds == ["bootstrap", "rejected", "kept", "done"]
    kept = events(tmp_path)[2]
    assert kept["valid"] == 80 and kept["kept"] > 0
    assert kept["tokens"] == 300

    assert "import of 'os' is not allowed" in fake.requests[1]["body"]["messages"][0]["content"]
    assert fake.requests[0]["auth"] == "Bearer test-key"
    assert fake.requests[0]["body"]["model"] == "test-model"
    assert (tmp_path / "ready").read_text().strip() == "60"
    assert sorted(p.name for p in (tmp_path / "corpus").iterdir()) == sorted(
        p.name for p in (tmp_path / "submit").iterdir()
    )
    assert (tmp_path / "logs" / "generators" / "round-02.py").exists()


def test_low_quality_generator_is_discarded_with_feedback(make_agent, tmp_path):
    junk = "```python\ndef generate(rng):\n    return bytes(rng.randrange(256) for _ in range(64))\n```"
    fake, agent = make_agent([answer(junk), answer(junk)])
    agent.bootstrap()
    corpus_before = len(list((tmp_path / "corpus").iterdir()))
    assert agent.attempt(1) is False
    assert len(list((tmp_path / "corpus").iterdir())) == corpus_before
    assert "0/80 valid" in agent.feedback
    assert "signature" in agent.feedback
    agent.attempt(2)
    assert "Here is the code that failed" in fake.requests[1]["body"]["messages"][0]["content"]


def test_crashing_generator_reports_its_errors(make_agent, tmp_path):
    broken = "```python\nimport struct\ndef generate(rng):\n    return struct.pack('>II', 1)\n```"
    fake, agent = make_agent([answer(broken)], rounds=1)
    agent.run()
    discarded = [e for e in events(tmp_path) if e["event"] == "discarded"]
    assert discarded and discarded[0]["failures"] == 80
    assert any("struct.error" in line for line in discarded[0]["errors"])
    assert "struct.error" in agent.feedback


def test_budget_error_stops_the_loop(make_agent, tmp_path):
    fake, agent = make_agent([(400, {"error": {"message": "Budget has been exceeded"}})], rounds=5)
    agent.run()
    kinds = [e["event"] for e in events(tmp_path)]
    assert kinds == ["bootstrap", "budget_exhausted", "done"]
    assert len(fake.requests) == 1


def test_server_errors_are_retried(make_agent, tmp_path, monkeypatch):
    monkeypatch.setattr("agent.llm.time.sleep", lambda _: None)
    fake, agent = make_agent([(503, {"error": "busy"}), answer(f"```python\n{GOOD}```")], rounds=1)
    agent.run()
    assert [e["event"] for e in events(tmp_path)] == ["bootstrap", "kept", "done"]
    assert len(fake.requests) == 2


def test_client_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr("agent.llm.time.sleep", lambda _: None)
    fake = FakeLLM([(500, {}), (500, {})])
    try:
        with pytest.raises(LLMError, match="HTTP 500"):
            Client(fake.url, "", "m", retries=1).complete([{"role": "user", "content": "hi"}])
    finally:
        fake.close()


def test_runs_without_llm(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OSS_CRS_LLM_API_URL", raising=False)
    code = format_agent.main(
        ["--corpus", str(tmp_path / "corpus"), "--log-dir", str(tmp_path / "logs"), "--bootstrap", "25"]
    )
    assert code == 0
    assert [e["event"] for e in events(tmp_path)] == ["bootstrap", "llm_disabled"]
    assert "[decoder-hunter] bootstrap written=25" in capsys.readouterr().out


def test_key_is_read_from_file(tmp_path, monkeypatch):
    key_file = tmp_path / "key"
    key_file.write_text("from-file\n")
    monkeypatch.setenv("OSS_CRS_LLM_API_URL", "http://llm:4000")
    monkeypatch.setenv("OSS_CRS_LLM_API_KEY_FILE", str(key_file))
    client = Client.from_env("m")
    assert client is not None
    assert client.api_key == "from-file"
    assert client.url == "http://llm:4000/chat/completions"


def test_generator_with_missing_imports_is_repaired(make_agent, tmp_path):
    no_imports = GOOD.replace("import struct\n", "").replace("import zlib\n", "")
    fake, agent = make_agent([answer(f"```python\n{no_imports}```")], rounds=1)
    agent.run()
    log = events(tmp_path)
    assert [e["event"] for e in log] == ["bootstrap", "repaired", "kept", "done"]
    assert log[1]["added_imports"] == ["struct", "zlib"]
