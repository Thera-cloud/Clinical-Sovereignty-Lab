"""Stored archetype links are 24h signatures. Readers re-sign them."""

from app.sse.infrastructure import r2_storage


def test_public_and_empty_urls_stay(monkeypatch):
    called = {"n": 0}

    def _no(key, expires_in=86400):
        called["n"] += 1
        return "should-not-run"

    monkeypatch.setattr(r2_storage, "presigned_url", _no)
    assert r2_storage.refresh_stored_url(None) is None
    assert r2_storage.refresh_stored_url("") == ""
    public = "https://pub-example.r2.dev/sse/archetype/u/archetype.png"
    assert r2_storage.refresh_stored_url(public) == public
    assert called["n"] == 0


def test_signed_url_is_resigned_from_object_key(monkeypatch):
    monkeypatch.setattr(r2_storage, "_R2_BUCKET", "nate-vault")
    seen = {}

    def _sign(key, expires_in=86400):
        seen["key"] = key
        return f"https://fresh.example/{key}"

    monkeypatch.setattr(r2_storage, "presigned_url", _sign)
    stale = (
        "https://acct.r2.cloudflarestorage.com/nate-vault/"
        "sse/archetype/u/archetype.png"
        "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Date=20260430T000000Z"
        "&X-Amz-Expires=86400&X-Amz-Signature=deadbeef"
    )
    out = r2_storage.refresh_stored_url(stale)
    assert seen["key"] == "sse/archetype/u/archetype.png"
    assert out == "https://fresh.example/sse/archetype/u/archetype.png"
    assert "X-Amz-Signature" not in out


def test_sign_failure_returns_original(monkeypatch):
    def _boom(key, expires_in=86400):
        raise RuntimeError("r2 down")

    monkeypatch.setattr(r2_storage, "presigned_url", _boom)
    stale = "https://acct.r2.cloudflarestorage.com/k.png?X-Amz-Algorithm=AWS4"
    assert r2_storage.refresh_stored_url(stale) == stale
