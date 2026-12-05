"""Publish demo concepts and read Demo Day's existing visit tracker."""

from html import escape
import json
import re
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup, Comment

from app.config import Settings
from shared.errors import ConfigurationError


class DemoCloudflare:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.account = settings.demo_cloudflare_account_id

    @property
    def can_publish(self) -> bool:
        return bool(
            self.account and self.settings.demo_cloudflare_zone_id
            and self.settings.demo_cloudflare_publish_token
        )

    @property
    def can_read(self) -> bool:
        return bool(self.account and self.settings.demo_cloudflare_d1_id and self.settings.demo_cloudflare_d1_read_token)

    def publish(self, slug: str, html: str) -> None:
        if not self.can_publish:
            raise ConfigurationError("Demo publishing is not configured.")
        host = urlsplit(self.settings.demo_preview_origin).hostname
        pattern = f"{host}/{slug}/*"
        worker = slug
        worker_source = (
            "export default {fetch(request) {"
            f"const page = {json.dumps(html)};"
            f"if (new URL(request.url).pathname !== '/{slug}/') return new Response(null, {{status:404}});"
            "if (!['GET','HEAD'].includes(request.method)) return new Response(null, {status:405});"
            "return new Response(request.method === 'HEAD' ? null : page, {headers:{"
            "'Content-Type':'text/html; charset=utf-8',"
            "'X-Robots-Tag':'noindex, nofollow', 'X-Content-Type-Options':'nosniff',"
            "'Referrer-Policy':'same-origin', 'Cache-Control':'no-store',"
            '"Content-Security-Policy":"default-src \'none\'; connect-src \'self\'; '
            "style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'\""
            "}});}};"
        )
        routes_path = f"/zones/{self.settings.demo_cloudflare_zone_id}/workers/routes"
        with self._client(self.settings.demo_cloudflare_publish_token) as client:
            routes = self._result(client.get(routes_path))
            route = next((entry for entry in routes if entry.get("pattern") == pattern), None)
            if route and route.get("script") != worker:
                raise ConfigurationError("That preview URL already has a different Worker route.")
            self._result(client.put(
                f"/accounts/{self.account}/workers/scripts/{worker}",
                files={
                    "metadata": (None, json.dumps({"main_module": "demo.mjs", "compatibility_date": "2026-11-30"}), "application/json"),
                    "demo.mjs": ("demo.mjs", worker_source, "application/javascript+module"),
                },
            ))
            if not route:
                self._result(client.post(routes_path, json={"pattern": pattern, "script": worker}))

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


_DEMO_ELEMENTS = {
    "a", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt",
    "em", "figure", "figcaption", "h1", "h2", "h3", "header", "hr", "li", "ol", "p",
    "section", "small", "span", "strong", "summary", "ul",
}


def _safe_demo_body(body_html: str) -> str:
    soup = BeautifulSoup(body_html, "html.parser")
    for tag in soup.find_all(["script", "style", "iframe", "template", "noscript"]):
        tag.decompose()
    for comment in soup.find_all(string=lambda node: isinstance(node, Comment)):
        comment.extract()
    for tag in soup.find_all(True):
        if tag.name not in _DEMO_ELEMENTS:
            tag.unwrap()
            continue
        tag.attrs = {
            key: value for key, value in tag.attrs.items()
            if key in {"class", "id", "aria-label", "aria-hidden"}
            or (tag.name == "a" and key == "href" and str(value).startswith("#"))
        }
    if len(soup.find_all("h1")) != 1:
        raise ConfigurationError("The demo design must contain a single main heading.")
    return str(soup)


def render_demo(
    slug: str, business_name: str, body_html: str, styles_css: str, phone: str | None,
) -> tuple[str, list[str]]:
    body = _safe_demo_body(body_html)
    styles = styles_css.replace("<", r"\3c ")
    tracker_input = json.dumps({"slug": slug, "name": business_name}).replace("<", "\\u003c")
    phone_digits = re.sub(r"[^\d+]", "", phone or "")
    phone_html = ""
    features = ["Custom homepage layout", "Example customer inquiry"]
    if phone and re.fullmatch(r"\+?[0-9]{10,15}", phone_digits):
        phone_html = f'<a href="tel:{phone_digits}">Call {escape(phone)}</a>'
        features.append("Tap-to-call business number")
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>{escape(business_name)} · Website concept</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#f7f5ee;color:#1b271e;font:1rem/1.55 system-ui,sans-serif}}
.scout-preview-content{{contain:paint;overflow-wrap:break-word}}
.scout-preview-notice,.scout-preview-actions{{position:relative;padding:1rem 5vw;background:#20392d;color:white;text-align:center}}
.scout-preview-actions{{display:flex;gap:1rem;align-items:center;justify-content:center;flex-wrap:wrap}}
.scout-preview-actions a{{color:inherit}}
.scout-preview-actions button,.scout-preview-dialog button{{padding:.65rem 1rem;font:inherit}}
.scout-preview-dialog{{width:min(92vw,30rem);border:1px solid #45584c;border-radius:.65rem;padding:1.25rem}}
.scout-preview-dialog form{{display:grid;gap:.75rem}}
.scout-preview-dialog textarea{{display:block;width:100%;min-height:5rem;font:inherit}}
@media(prefers-reduced-motion:reduce){{*,*::before,*::after{{animation:none!important;transition:none!important;scroll-behavior:auto!important}}}}
</style></head><body>
<div class="scout-preview-notice">Website concept by Demo Day Studio · Unofficial preview</div>
<main class="scout-preview-content"><template shadowrootmode="open">
  <style>*{{box-sizing:border-box}} {styles}</style><div class="concept">{body}</div>
</template></main>
<footer class="scout-preview-actions">
  <button id="scout-show-inquiry" type="button">Try an example inquiry</button>{phone_html}
</footer>
<dialog class="scout-preview-dialog" id="scout-inquiry-dialog" aria-labelledby="scout-inquiry-title">
  <form method="dialog">
    <h2 id="scout-inquiry-title">Example customer inquiry</h2>
    <label>What would you like help with?<textarea placeholder="Describe an example project"></textarea></label>
    <small>Demo only. Nothing is sent.</small>
    <button>Done</button>
  </form>
</dialog>
<script>
const dialog = document.getElementById('scout-inquiry-dialog');
document.getElementById('scout-show-inquiry').addEventListener('click', () => dialog.showModal());
const demo = {tracker_input};
const source = new URLSearchParams(location.search).get('r') || '';
let visitId = null, seconds = 0, last = performance.now(), visible = !document.hidden;
function report() {{
  const now = performance.now();
  if (visible) seconds += (now - last) / 1000;
  last = now;
  visible = !document.hidden;
  if (visitId) navigator.sendBeacon('/_t/p', JSON.stringify({{id: visitId, s: Math.round(seconds)}}));
}}
let owner = false;
try {{owner = localStorage.getItem('dds_me') === '1';}} catch {{}}
if (!owner) {{
  fetch('/_t/v', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{...demo, src: source, ref: document.referrer}}), keepalive: true}})
    .then((response) => response.json())
    .then((result) => {{visitId = result.id;}})
    .catch(() => {{}});
  document.addEventListener('visibilitychange', report);
  window.addEventListener('pagehide', report);
  setInterval(report, 15000);
}}
</script></body></html>"""
    return html, features


def validate_demo_layout(html: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            preview = "https://scoutlead-preview.invalid/"
            page.route(preview, lambda route: route.fulfill(
                content_type="text/html; charset=utf-8", body=html,
            ))
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            for width in (390, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                page.goto(preview, wait_until="domcontentloaded", timeout=10_000)
                if page.locator(".concept").count() != 1 or page.locator(".concept h1").count() != 1:
                    raise ConfigurationError("The generated demo content did not render.")
                if (
                    page.evaluate("document.documentElement.scrollWidth") > width + 1
                    or page.locator(".concept").evaluate("(element) => element.scrollWidth") > width + 1
                ):
                    raise ConfigurationError(f"The generated demo has horizontal overflow at {width}px.")
            page.get_by_role("button", name="Try an example inquiry").click(timeout=3000)
            if not page.locator("#scout-inquiry-dialog").is_visible() or errors:
                raise ConfigurationError("The generated demo interaction did not pass its browser check.")
        finally:
            browser.close()
