"""Every test client sends the claim-feed API key unless a test removes it."""
import pytest
from fastapi.testclient import TestClient

TEST_KEY = "test-feed-key-0123456789"
_original = TestClient.__init__


@pytest.fixture(autouse=True)
def feed_key(monkeypatch):
    monkeypatch.setenv("PRECEPT_API_KEY", TEST_KEY)

    def init(self, *args, **kwargs):
        _original(self, *args, **kwargs)
        self.headers["X-API-Key"] = TEST_KEY
    monkeypatch.setattr(TestClient, "__init__", init)
