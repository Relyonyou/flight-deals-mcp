from flight_deals_mcp.settings import Settings


def test_settings_use_official_flyai_endpoint(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.delenv("FLYAI_MCP_URL", raising=False)

    settings = Settings.from_env()

    assert settings.flyai_mcp_url == "https://flyai.open.fliggy.com/mcp"
    assert settings.flyai_api_key.get_secret_value() == "formal-test-key"
    assert settings.provider_concurrency == 4
    assert settings.search_timeout_seconds == 60
