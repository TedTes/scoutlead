"""Read Demo Day's existing visit tracker."""

import httpx

from app.config import Settings
from shared.errors import ConfigurationError


class DemoCloudflare:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.account = settings.demo_cloudflare_account_id

    @property
    def can_read(self) -> bool:
        return bool(self.account and self.settings.demo_cloudflare_d1_id and self.settings.demo_cloudflare_d1_read_token)

    def visits(self, slug: str, *, after: tuple[int, str] | None = None) -> list[dict]:
        if not self.can_read:
            raise ConfigurationError("Demo visit tracking is not configured.")
        try:
            with self._client(self.settings.demo_cloudflare_d1_read_token) as client:
                result = self._result(client.post(
                    f"/accounts/{self.account}/d1/database/{self.settings.demo_cloudflare_d1_id}/query",
                    json={
                        "sql": (
                            "SELECT v.id, v.started_at, v.src, v.seconds, v.last_at, "
                            "(SELECT COUNT(DISTINCT n.slug) FROM visits n "
                            "WHERE n.visitor = v.visitor AND n.started_at BETWEEN v.started_at - 10000 AND v.started_at + 10000) AS burst "
                            "FROM visits v WHERE v.slug = ? "
                            + ("AND (v.last_at, v.id) > (?, ?) ORDER BY v.last_at, v.id LIMIT 100"
                               if after is not None else "ORDER BY v.started_at DESC, v.id DESC LIMIT 50")
                        ),
                        "params": [slug, *after] if after is not None else [slug],
                    },
                ))
            if result and result[0]["success"]:
                return result[0]["results"]
        except (httpx.RequestError, KeyError, TypeError) as exc:
            raise ConfigurationError("Demo visits could not be read from Cloudflare.") from exc
        raise ConfigurationError("Cloudflare did not return demo visits.")

    @staticmethod
    def _client(token: str | None) -> httpx.Client:
        return httpx.Client(
            base_url="https://api.cloudflare.com/client/v4",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20.0,
        )

    @staticmethod
    def _result(response: httpx.Response):
        try:
            response.raise_for_status()
            payload = response.json()
            if payload["success"]:
                return payload["result"]
        except (httpx.HTTPStatusError, ValueError, KeyError):
            pass
        raise ConfigurationError(f"Cloudflare could not complete the demo request (HTTP {response.status_code}).")
