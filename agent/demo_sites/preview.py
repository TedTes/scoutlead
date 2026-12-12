"""Render a static private preview from structured demo output."""

from html import escape

from bs4 import BeautifulSoup, Comment

from shared.errors import ConfigurationError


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


def render_preview(business_name: str, body_html: str, styles_css: str) -> str:
    body = _safe_demo_body(body_html)
    styles = styles_css.replace("<", r"\3c ")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
  <title>{escape(business_name)} · Website concept</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font: 1rem/1.55 system-ui, sans-serif; }}
    .concept {{ overflow-wrap: anywhere; }}
    {styles}
    @media (prefers-reduced-motion: reduce) {{
      *, *::before, *::after {{ animation: none !important; transition: none !important; }}
    }}
  </style>
</head>
<body><main class="concept">{body}</main></body>
</html>"""
