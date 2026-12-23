import pytest
from xera.routes_developers import clean_url


def test_accepts_public_https():
    assert clean_url("https://Example.com/app/") == ("https://example.com/app", "example.com")


@pytest.mark.parametrize("bad", ["http://example.com", "https://127.0.0.1", "https://localhost", "https://user:pw@example.com",
                                 "https://example.com:8443", "javascript:alert(1)", "", "https://x.internal", "example.com"])
def test_rejects_bad_urls(bad):
    with pytest.raises(ValueError):
        clean_url(bad)
