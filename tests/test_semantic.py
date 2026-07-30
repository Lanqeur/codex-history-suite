from __future__ import annotations

from codex_history.semantic import EMBEDDING_MAX_ATTEMPTS, embed_with_retry


def test_embedding_retry_can_recover_after_a_sustained_transient_failure(
    monkeypatch,
):
    calls = 0

    class TransientClient:
        def embed(self, texts):
            nonlocal calls
            calls += 1
            if calls < EMBEDDING_MAX_ATTEMPTS:
                raise OSError("temporary TLS disconnect")
            return [[0.0, 1.0] for _text in texts], 7

    monkeypatch.setattr("codex_history.semantic.time.sleep", lambda _seconds: None)
    vectors, tokens, attempts = embed_with_retry(
        TransientClient(),
        ["first", "second"],
    )
    assert calls == EMBEDDING_MAX_ATTEMPTS
    assert attempts == EMBEDDING_MAX_ATTEMPTS
    assert tokens == 7
    assert vectors == [[0.0, 1.0], [0.0, 1.0]]
