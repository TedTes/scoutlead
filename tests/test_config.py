from app.config import Settings
from campaigns.schemas import CampaignCreate
import pytest
from pydantic import ValidationError

from db.session import DatabaseConfigurationError, normalize_database_url
from source_providers.registry import SourceProviderRegistry


def test_settings_accepts_comma_separated_cors_origins(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://web.example.com, https://admin.example.com")

    settings = Settings()

    assert settings.cors_origins == ["https://web.example.com", "https://admin.example.com"]


def test_settings_accepts_json_cors_origins(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", '["https://web.example.com"]')

    settings = Settings()

    assert settings.cors_origins == ["https://web.example.com"]


def test_settings_accepts_dev_environment(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "dev")

    settings = Settings()

    assert settings.environment == "dev"


def test_settings_accepts_gmail_email_provider(monkeypatch) -> None:
    monkeypatch.setenv("EMAIL_PROVIDER", "gmail")

    settings = Settings()

    assert settings.email_provider == "gmail"


def test_settings_requires_bucket_for_s3_capture_storage(monkeypatch) -> None:
    monkeypatch.setenv("WEBSITE_CAPTURE_STORAGE_BACKEND", "s3")
    monkeypatch.delenv("WEBSITE_CAPTURE_S3_BUCKET", raising=False)

    with pytest.raises(ValidationError, match="WEBSITE_CAPTURE_S3_BUCKET is required"):
        Settings(_env_file=None)


def test_settings_accepts_s3_capture_storage(monkeypatch) -> None:
    monkeypatch.setenv("WEBSITE_CAPTURE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("WEBSITE_CAPTURE_S3_BUCKET", "capture-bucket")

    settings = Settings(_env_file=None)

    assert settings.website_capture_storage_backend == "s3"
    assert settings.website_capture_s3_bucket == "capture-bucket"


def test_settings_accepts_active_apify_sources(monkeypatch) -> None:
    monkeypatch.setenv("APIFY_API_TOKEN", "global-token")
    monkeypatch.setenv(
        "APIFY_SOURCE_HOMESTARS",
        (
            '{"id":"homestars","label":"HomeStars","actor_id":"owner/homestars",'
            '"input_kind":"text_query","search_url_template":"https://example.test/{{query_slug}}",'
            '"capabilities":["trade_directory"],"country_codes":["CA"],"detail":"Canadian trades",'
            '"input_template":{"search":"{{query}}","maxResults":"{{limit}}"}}'
        ),
    )

    settings = Settings()
    sources = settings.apify_source_configs
    sources_by_id = {source["id"]: source for source in sources}

    assert sorted(source["id"] for source in sources) == ["homestars"]
    assert sources_by_id["homestars"]["label"] == "HomeStars"
    assert sources_by_id["homestars"]["input_kind"] == "text_query"
    assert (
        sources_by_id["homestars"]["search_url_template"]
        == "https://example.test/{{query_slug}}"
    )
    assert sources_by_id["homestars"]["input_template"] == {
        "search": "{{query}}",
        "maxResults": "{{limit}}",
    }
    registry = SourceProviderRegistry.configured(
        google_places_configured=False,
        search_configured=False,
        openstreetmap_enabled=False,
        apify_sources=sources,
    )
    provider = registry.provider("homestars")
    assert provider is not None and provider.enabled
    assert provider.capabilities == {"trade_directory"}
    assert provider.country_codes == {"CA"}
    assert provider.detail == "Canadian trades"


def test_settings_derives_apify_source_id_from_env_name(monkeypatch) -> None:
    monkeypatch.setenv("APIFY_API_TOKEN", "global-token")
    monkeypatch.setenv(
        "APIFY_SOURCE_LOCAL_DIRECTORY",
        '{"label":"Local directory","actor_id":"owner/local-directory","input_template":{"query":"{{query}}"}}',
    )

    sources = Settings().apify_source_configs

    assert len(sources) == 1
    assert sources[0]["id"] == "local_directory"
    assert sources[0]["label"] == "Local directory"


def test_settings_rejects_apify_source_id_that_does_not_match_env_name(monkeypatch) -> None:
    monkeypatch.setenv("APIFY_SOURCE_LOCAL_DIRECTORY", '{"id":"homestars","actor_id":"owner/source"}')

    with pytest.raises(ValueError, match="does not match source 'local_directory'"):
        Settings().apify_source_configs


def test_settings_skips_disabled_apify_source_env(monkeypatch) -> None:
    monkeypatch.setenv("APIFY_SOURCE_LOCAL_DIRECTORY", '{"id":"local_directory","enabled":false}')

    assert Settings().apify_source_configs == []


def test_settings_skips_disabled_legacy_apify_sources(monkeypatch) -> None:
    monkeypatch.setenv("APIFY_API_TOKEN", "global-token")
    monkeypatch.setenv(
        "APIFY_SOURCES",
        (
            '[{"id":"local_directory","actor_id":"owner/local-directory","enabled":false,'
            '"input_template":{"search":"{{query}}","maxResults":"{{limit}}"}}]'
        ),
    )

    sources = Settings().apify_source_configs

    assert sources == []


def test_settings_accepts_discovery_source_recipes(monkeypatch) -> None:
    monkeypatch.setenv(
        "DISCOVERY_SOURCE_RECIPES",
        '[{"id":"chamber","domain":"example.ca","query_template":"site:{{domain}} {{query}}"}]',
    )

    recipes = Settings().discovery_source_recipe_configs

    assert recipes == [
        {
            "id": "chamber",
            "domain": "example.ca",
            "query_template": "site:{{domain}} {{query}}",
        }
    ]


def test_database_url_normalizes_railway_postgres_url() -> None:
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/db")
        == "postgresql+psycopg://user:pass@host:5432/db"
    )


def test_database_url_rejects_empty_value() -> None:
    with pytest.raises(DatabaseConfigurationError, match="DATABASE_URL is empty"):
        normalize_database_url("")


def test_database_url_rejects_unresolved_railway_reference() -> None:
    with pytest.raises(DatabaseConfigurationError, match="unresolved variable reference"):
        normalize_database_url("${{postgres.DATABASE_URL}}")


def test_database_url_rejects_sqlite_runtime_urls() -> None:
    with pytest.raises(DatabaseConfigurationError, match="Postgres URL"):
        normalize_database_url("sqlite:///./data/soutlead.db")


def test_campaign_create_requires_explicit_setup_fields() -> None:
    with pytest.raises(ValidationError):
        CampaignCreate(product_id="product_123")
