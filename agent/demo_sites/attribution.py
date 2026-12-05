"""Per-touch links compatible with the preview tracker's existing source field."""
import re
from secrets import token_urlsafe
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CHANNEL_TAGS = {"email": "e", "sms": "t", "text": "t", "instagram": "i"}
TAG_CHANNELS = {"e": "email", "t": "text", "i": "instagram"}
TOUCH_TAG = re.compile(r"[eti]_[A-Za-z0-9_-]{16}")
URL_PATTERN = re.compile(r"https://[^\s<>]+")


def tracked_demo_link(url: str, channel: str) -> str:
    prefix = CHANNEL_TAGS.get(channel)
    if not prefix:
        return url
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "r"]
    query.append(("r", f"{prefix}_{token_urlsafe(12)}"))
    return urlunsplit(parts._replace(query=urlencode(query)))


def touch_token(url: str | None) -> str | None:
    if not url:
        return None
    try:
        tag = dict(parse_qsl(urlsplit(url).query)).get("r", "")
    except ValueError:
        return None
    return tag if TOUCH_TAG.fullmatch(tag) else None


def find_tracked_demo_link(text: str) -> str | None:
    links = (match.rstrip(").,]") for match in URL_PATTERN.findall(text))
    return next((link for link in links if touch_token(link)), None)
