import io
import os
import sys
import time
import urllib.error

os.environ["NAV_LLM"] = "off"   # tests never call the real model providers

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm  # noqa: E402


def _429(retry_after, body):
    return urllib.error.HTTPError("u", 429, "Too Many Requests", {"retry-after": retry_after}, io.BytesIO(body))


def test_retry_wait_daily_cap_benches_long():
    exc = _429("91", b'{"error":{"message":"tokens per day (TPD): Limit 200000, try again in 1m30s"}}')
    assert llm._retry_wait(exc) == llm.DAILY_WAIT


def test_retry_wait_short_429_uses_header_capped():
    assert llm._retry_wait(_429("3", b'{"error":{"message":"tokens per minute"}}')) == 3.0
    assert llm._retry_wait(_429("600", b'{"error":{"message":"per minute"}}')) == llm.MAX_429_WAIT
    assert llm._retry_wait(_429(None, b"")) == llm.MAX_429_WAIT   # no header: short bench, next call retries
    assert llm._retry_wait(_429("soon", b"")) == llm.MAX_429_WAIT


def test_retry_wait_other_http_errors_get_cooldown():
    exc = urllib.error.HTTPError("u", 500, "ISE", {}, io.BytesIO(b""))
    assert llm._retry_wait(exc) == llm.COOLDOWN


def test_429_falls_through_to_next_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "USAGE_FILE", tmp_path / "usage.json")
    monkeypatch.setattr(llm, "ENV_FILE", tmp_path / "llm.env")
    (tmp_path / "llm.env").write_text("GROQ_API_KEY=g\nGEMINI_API_KEY=m\n")
    monkeypatch.delenv("NAV_LLM", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    llm._down_until.clear()
    llm._last_call.clear()
    calls = []

    def groq_429(*a):
        calls.append("groq")
        raise _429("91", b'{"error":{"message":"tokens per day (TPD)"}}')

    def gemini_ok(*a):
        calls.append("gemini")
        return '{"bullets": ["fine"]}'

    monkeypatch.setattr(llm, "CALLERS", {"groq": groq_429, "gemini": gemini_ok})
    try:
        res = llm.complete("test", as_json=True)
        assert res == ("gemini", '{"bullets": ["fine"]}')
        assert calls == ["groq", "gemini"]
        assert llm._down_until["groq"] - time.time() > llm.DAILY_WAIT - 5
    finally:
        llm._down_until.clear()
        llm._last_call.clear()
        os.environ["NAV_LLM"] = "off"
