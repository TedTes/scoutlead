from __future__ import annotations

import ipaddress
import socket
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from website_capture.contracts import ViewportCapture, WebsiteCaptureResult


VIEWPORTS = (
    ("desktop", 1440, 1000),
    ("mobile", 390, 844),
)


class PlaywrightBrowserCapture:
    key = "playwright"

    def __init__(
        self,
        *,
        timeout_seconds: float = 25.0,
        max_screenshot_height: int = 8000,
        viewport_only: bool = False,
    ) -> None:
        self.timeout_ms = max(1, round(timeout_seconds * 1000))
        self.max_screenshot_height = max(844, max_screenshot_height)
        self.viewport_only = viewport_only

    def capture(self, url: str) -> WebsiteCaptureResult:
        _require_public_http_url(url)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Website capture requires the optional Playwright dependency. "
                "Install with `pip install -e '.[website-capture]'` and run "
                "`playwright install chromium`."
            ) from exc

        captures: list[ViewportCapture] = []
        final_url = url
        title: str | None = None
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for name, width, height in VIEWPORTS:
                    context = browser.new_context(
                        viewport={"width": width, "height": height},
                        device_scale_factor=1,
                        ignore_https_errors=True,
                        java_script_enabled=True,
                        service_workers="block" if self.viewport_only else "allow",
                    )
                    try:
                        context.route(
                            "**/*",
                            _read_only_route if self.viewport_only else _safe_route,
                        )
                        page = context.new_page()
                        response = page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=self.timeout_ms,
                        )
                        try:
                            page.wait_for_load_state("networkidle", timeout=min(5000, self.timeout_ms))
                        except Exception:
                            pass
                        final_url = page.url
                        _require_public_http_url(final_url)
                        title = title or page.title().strip() or None
                        metrics = _page_metrics(page)
                        metrics["status_code"] = response.status if response else None
                        facts = _rubric_facts(page)
                        screenshot = page.screenshot(
                            full_page=not self.viewport_only and bool(
                                metrics["document_height"] <= self.max_screenshot_height
                            ),
                            type="png",
                        )
                        if name == "desktop":
                            contact_page = _contact_page_facts(page, facts, timeout_ms=self.timeout_ms)
                            if contact_page is not None:
                                facts["contact_page"] = contact_page
                        captures.append(
                            ViewportCapture(
                                name=name,
                                width=width,
                                height=height,
                                screenshot=screenshot,
                                metrics=metrics,
                                facts=facts,
                            )
                        )
                    finally:
                        context.close()
            finally:
                browser.close()
        return WebsiteCaptureResult(
            requested_url=url,
            final_url=final_url,
            captured_at=datetime.now(timezone.utc).isoformat(),
            title=title,
            viewports=captures,
            page_metrics=_aggregate_metrics(captures),
        )


def _page_metrics(page) -> dict[str, float | int | bool | str | None]:
    return dict(
        page.evaluate(
            """
            () => {
              const root = document.documentElement;
              const body = document.body;
              const interactive = Array.from(document.querySelectorAll(
                'a[href], button, input, select, textarea, [role="button"]'
              ));
              const visible = interactive.filter((element) => {
                const style = getComputedStyle(element);
                const rect = element.getBoundingClientRect();
                return style.visibility !== 'hidden' && style.display !== 'none' &&
                  rect.width > 0 && rect.height > 0;
              });
              const smallTargets = visible.filter((element) => {
                const rect = element.getBoundingClientRect();
                return rect.width < 44 || rect.height < 44;
              });
              const images = Array.from(document.images);
              const brokenImages = images.filter((image) => image.complete && image.naturalWidth === 0);
              const text = (body?.innerText || '').replace(/\\s+/g, ' ').trim();
              const documentWidth = Math.max(root?.scrollWidth || 0, body?.scrollWidth || 0);
              const documentHeight = Math.max(root?.scrollHeight || 0, body?.scrollHeight || 0);
              return {
                document_width: documentWidth,
                document_height: documentHeight,
                horizontal_overflow_px: Math.max(0, documentWidth - window.innerWidth),
                word_count: text ? text.split(' ').length : 0,
                heading_count: document.querySelectorAll('h1, h2, h3').length,
                h1_count: document.querySelectorAll('h1').length,
                nav_count: document.querySelectorAll('nav').length,
                interactive_count: visible.length,
                small_tap_target_ratio: visible.length ? smallTargets.length / visible.length : 0,
                image_count: images.length,
                broken_image_count: brokenImages.length,
                has_viewport_meta: Boolean(document.querySelector('meta[name="viewport"]')),
                has_title: Boolean(document.title?.trim()),
                has_meta_description: Boolean(document.querySelector('meta[name="description"]')),
              };
            }
            """
        )
    )


# Read-only page facts for the website scoring rubric.  Values are raw observations;
# the pass/partial/fail decisions live in ``website_scoring.code_checks``.
RUBRIC_FACTS_SCRIPT = """
() => {
  const vh = window.innerHeight;
  const body = document.body;
  const text = (body?.innerText || '').replace(/\\s+/g, ' ').trim();
  const visible = (el) => {
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 0 && rect.height > 0;
  };
  const inFirstScreen = (el) => {
    const rect = el.getBoundingClientRect();
    return rect.top < vh && rect.bottom > 0;
  };
  const label = (el) => (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
  const ctaPattern = /(quote|estimate|book|schedule|call|contact|get started|request|appointment)/i;
  const telLinks = Array.from(document.querySelectorAll('a[href^="tel:"]')).filter(visible);
  const ctas = Array.from(document.querySelectorAll('a[href], button, [role="button"], input[type="submit"]'))
    .filter(visible)
    .filter((el) => ctaPattern.test(label(el)) || (el.getAttribute('href') || '').startsWith('tel:'));
  const inNav = (el) => Boolean(el.closest('nav, header'));
  const firstScreenCtas = ctas.filter(inFirstScreen);
  const pinned = (el) => {
    for (let node = el; node && node !== body; node = node.parentElement) {
      const position = getComputedStyle(node).position;
      if (position === 'fixed' || position === 'sticky') return true;
    }
    return false;
  };
  const fieldHint = (input) => {
    const labelled = input.id ? document.querySelector(`label[for="${CSS.escape(input.id)}"]`) : null;
    return [input.type, input.name, input.placeholder, input.getAttribute('aria-label'), labelled ? label(labelled) : '']
      .filter(Boolean).join(' ').toLowerCase().slice(0, 80);
  };
  const forms = Array.from(document.querySelectorAll('form')).map((form) => {
    const fields = Array.from(form.querySelectorAll('input, select, textarea')).filter((input) =>
      !['hidden', 'submit', 'button', 'reset', 'image'].includes((input.type || '').toLowerCase()));
    const visibleFields = fields.filter(visible);
    const hints = visibleFields.map(fieldHint);
    const action = (form.getAttribute('action') || '').toLowerCase();
    return {
      field_count: visibleFields.length,
      hidden_field_count: fields.length - visibleFields.length,
      has_submit: Array.from(form.querySelectorAll('button, input[type="submit"], input[type="image"]')).some(visible),
      has_choice: visibleFields.some((input) => input.tagName === 'SELECT' || ['radio', 'checkbox'].includes(input.type)),
      has_file: visibleFields.some((input) => input.type === 'file'),
      has_textarea: visibleFields.some((input) => input.tagName === 'TEXTAREA'),
      // Purpose signals: a quote/contact form asks how to reach the customer.
      has_contact_field: hints.some((hint) => /(email|e-mail|phone|tel|mobile|name|message|address|postal|zip|details|project|service|describe)/.test(hint)),
      is_search: Boolean(form.querySelector('input[type="search"]')) || form.getAttribute('role') === 'search'
        || /search/.test(action) || hints.some((hint) => /^(search|text (q|s)\\b)/.test(hint)),
      is_login: Boolean(form.querySelector('input[type="password"]')),
      field_hints: hints.slice(0, 12),
      visible: visible(form),
    };
  });
  const widgetDomains = [
    'jotform.com', 'typeform.com', 'hsforms.com', 'wufoo.com', 'formstack.com',
    'cognitoforms.com', 'housecallpro.com', 'getjobber.com', 'servicetitan.com', 'calendly.com',
  ];
  const isPossibleWidget = (src) => {
    try {
      const { hostname, pathname, protocol } = new URL(src);
      if (protocol !== 'http:' && protocol !== 'https:') return false;
      return (hostname === 'docs.google.com' && pathname.startsWith('/forms/')) ||
        widgetDomains.some((domain) => hostname === domain || hostname.endsWith('.' + domain));
    } catch {
      return false;
    }
  };
  const formFrames = Array.from(document.querySelectorAll('iframe[src]')).filter(visible)
    .map((frame) => frame.src).filter(isPossibleWidget)
    .slice(0, 5);
  const contactLink = Array.from(document.querySelectorAll('a[href]')).map((anchor) => ({
    href: anchor.href, text: label(anchor).slice(0, 60),
  })).find((link) => {
    try {
      const url = new URL(link.href);
      return url.origin === location.origin && url.pathname !== location.pathname &&
        /(contact|quote|estimate|book|request)/i.test(url.pathname + ' ' + link.text);
    } catch (error) {
      return false;
    }
  });
  const schemaTypes = [];
  const walk = (value) => {
    if (Array.isArray(value)) { value.forEach(walk); return; }
    if (value && typeof value === 'object') {
      if (value['@type']) schemaTypes.push(...[].concat(value['@type']).map(String));
      if (value['@graph']) walk(value['@graph']);
    }
  };
  document.querySelectorAll('script[type="application/ld+json"]').forEach((script) => {
    try { walk(JSON.parse(script.textContent || '')); } catch (error) { /* invalid JSON-LD */ }
  });
  document.querySelectorAll('[itemtype]').forEach((el) => {
    schemaTypes.push((el.getAttribute('itemtype') || '').split('/').pop());
  });
  const footer = document.querySelector('footer');
  const fontSizes = Array.from(document.querySelectorAll('p')).filter(visible).slice(0, 40)
    .map((el) => parseFloat(getComputedStyle(el).fontSize)).filter(Boolean).sort((a, b) => a - b);
  return {
    text_excerpt: text.slice(0, 6000),
    footer_text: (footer ? footer.innerText : text.slice(-800)).replace(/\\s+/g, ' ').trim().slice(-600),
    h1_texts: Array.from(document.querySelectorAll('h1')).map((h) => label(h)).filter(Boolean).slice(0, 3),
    title: (document.title || '').trim().slice(0, 200),
    meta_description: (document.querySelector('meta[name="description"]')?.content || '').trim().slice(0, 300),
    tel_links: telLinks.map((anchor) => anchor.getAttribute('href')).slice(0, 5),
    tel_in_first_screen: telLinks.some(inFirstScreen),
    cta_first_screen: firstScreenCtas.filter((el) => !inNav(el)).map(label).filter(Boolean).slice(0, 5),
    cta_first_screen_nav: firstScreenCtas.filter(inNav).map(label).filter(Boolean).slice(0, 5),
    pinned_contact: ctas.filter(pinned).map(label).filter(Boolean).slice(0, 3),
    forms: forms.slice(0, 10),
    form_frames: formFrames,
    mailto_count: document.querySelectorAll('a[href^="mailto:"]').length,
    contact_link: contactLink ? contactLink.href : null,
    schema_types: Array.from(new Set(schemaTypes.filter(Boolean))).slice(0, 20),
    body_font_px: fontSizes.length ? fontSizes[Math.floor(fontSizes.length / 2)]
      : parseFloat(getComputedStyle(body || document.documentElement).fontSize) || null,
    image_urls: Array.from(document.images).map((img) => img.currentSrc || img.src).filter(Boolean).slice(0, 60),
  };
}
"""


def _rubric_facts(page) -> dict[str, Any]:
    try:
        facts = page.evaluate(RUBRIC_FACTS_SCRIPT)
    except Exception:
        return {}
    return dict(facts) if isinstance(facts, dict) else {}


def _contact_page_facts(page, facts: dict[str, Any], *, timeout_ms: int) -> dict[str, Any] | None:
    """Visit one same-site contact/quote link so forms one click away are counted.

    A page that fails to load, returns an error status or leaves the site is
    recorded as not loaded, so checks report unknown instead of reading an error page.
    """
    link = facts.get("contact_link")
    if not isinstance(link, str) or not link:
        return None
    try:
        _require_public_http_url(link)
        response = page.goto(link, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=min(4000, timeout_ms))
        except Exception:
            pass
        status = response.status if response else None
        same_site = urlparse(page.url).hostname == urlparse(link).hostname
        if type(status) is not int or not 200 <= status < 300 or not same_site:
            return {"url": link, "loaded": False, "status_code": status,
                    "reason": "left the site" if not same_site else f"HTTP {status}"}
        contact = _rubric_facts(page)
    except Exception as exc:
        return {"url": link, "loaded": False, "status_code": None, "reason": type(exc).__name__}
    return {
        "url": page.url,
        "loaded": True,
        "status_code": status,
        "forms": contact.get("forms") or [],
        "form_frames": contact.get("form_frames") or [],
        "text_excerpt": str(contact.get("text_excerpt") or "")[:2500],
        "tel_links": contact.get("tel_links") or [],
    }


def _aggregate_metrics(
    captures: list[ViewportCapture],
) -> dict[str, float | int | bool | str | None]:
    by_name = {capture.name: capture.metrics for capture in captures}
    mobile = by_name.get("mobile", {})
    desktop = by_name.get("desktop", {})
    return {
        "desktop_status_code": desktop.get("status_code"),
        "mobile_status_code": mobile.get("status_code"),
        "mobile_horizontal_overflow_px": mobile.get("horizontal_overflow_px"),
        "mobile_small_tap_target_ratio": mobile.get("small_tap_target_ratio"),
        "mobile_viewport_present": mobile.get("has_viewport_meta"),
        "heading_count": desktop.get("heading_count"),
        "word_count": desktop.get("word_count"),
        "broken_image_count": desktop.get("broken_image_count"),
    }


def _safe_route(route, request) -> None:
    try:
        _require_public_http_url(request.url)
    except ValueError:
        route.abort("blockedbyclient")
        return
    route.continue_()


def _read_only_route(route, request) -> None:
    if request.method not in {"GET", "HEAD"}:
        route.abort("blockedbyclient")
        return
    _safe_route(route, request)


def _require_public_http_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("website capture only supports public HTTP(S) URLs")
    if parsed.username or parsed.password:
        raise ValueError("website capture does not allow URL credentials")
    addresses = _resolved_addresses(parsed.hostname)
    if not addresses:
        raise ValueError("website hostname could not be resolved")
    if any(not address.is_global for address in addresses):
        raise ValueError("website capture blocks local and private network addresses")


@lru_cache(maxsize=1024)
def _resolved_addresses(hostname: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    try:
        records = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return ()
    values = {
        ipaddress.ip_address(record[4][0].split("%", 1)[0])
        for record in records
    }
    return tuple(sorted(values, key=str))
