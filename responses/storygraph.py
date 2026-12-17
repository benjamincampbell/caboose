import logging
import re
from html.parser import HTMLParser

import requests

from bot.response import response
from bot.colors import color

logger = logging.getLogger("log")

UA = "Mozilla/5.0 (compatible; caboose-irc-bot)"

# matches /books/<uuid>, /review/<uuid>, /book/<slug>, /booksearch?book_id=<uuid>
SG_ID_RE = re.compile(
    r"(?:/books|/review)/([a-f0-9\-]{36})"
    r"|book_id=([a-f0-9\-]{36})"
    r"|/book/([a-f0-9\-]{36})",
    re.IGNORECASE,
)


def _extract_book_id(page):
    """Pull a book UUID out of a StoryGraph URL path/query."""
    m = SG_ID_RE.search(page)
    if not m:
        return None
    return next((g for g in m.groups() if g), None)


class _MetaParser(HTMLParser):
    """Grab <title> and og:/twitter: meta tags from an HTML page."""

    def __init__(self):
        super().__init__()
        self.title = None
        self.meta = {}
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content")
            if key and content:
                key = key.lower()
                if key.startswith("og:") or key.startswith("twitter:") or key in ("title", "description"):
                    self.meta[key] = content

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and data:
            self.title = (self.title or "") + data


def _fetch_page(url):
    """Fetch a StoryGraph page, returning HTML or None.

    StoryGraph sits behind Cloudflare, so plain requests may get a 403.
    In that case, if the bot has a Google CSE configured, use it to
    resolve the title via the search index instead.
    """
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=10)
        if r.status_code == 200 and "Just a moment" not in r.text:
            return r.text
        logger.info("storygraph: HTTP %s for %s", r.status_code, url)
    except Exception as e:
        logger.warning("storygraph: fetch error: {0}".format(e))
    return None


def _lookup_via_cse(bot, query):
    """Use the bot's existing Google CSE to find the book title."""
    try:
        cse_id = bot.SECRETS["other"]["google_cse_id"]
        res = bot.google_search_service.cse().list(q=query, cx=cse_id, num=1).execute()
        item = res["items"][0]
        return item.get("title")
    except Exception as e:
        logger.warning("storygraph: CSE lookup failed: {0}".format(e))
        return None


def _clean_title(raw):
    """Storygraph titles usually arrive like 'Title by Author | The StoryGraph'."""
    if not raw:
        return None
    raw = raw.split("|")[0].strip()
    return raw or None


@response("app.thestorygraph.com")
def storygraph(bot, line):
    page = line.link_match.group(4)  # path portion of the URL
    book_id = _extract_book_id(page)
    if not book_id:
        # Not a book link (could be /review, /user, etc.) - nothing to expand
        return

    url = "https://app.thestorygraph.com/books/{0}".format(book_id)
    html = _fetch_page(url)

    title = author = None
    awards = []

    if html:
        parser = _MetaParser()
        try:
            parser.feed(html)
        except Exception as e:
            logger.warning("storygraph: parse error: {0}".format(e))

        title = _clean_title(parser.title)
        if not title:
            title = _clean_title(parser.meta.get("og:title") or parser.meta.get("twitter:title"))
        author = parser.meta.get("og:article:author") or parser.meta.get("author")
        desc = parser.meta.get("og:description") or parser.meta.get("description") or ""
        # author sometimes shows up in the description, e.g. "by Dan Simmons ..."
        if not author and desc:
            m = re.search(r"\bby\s+((?:[A-Z][\w'.\-]+)(?:\s+[A-Z][\w'.\-]+)*)", desc)
            if m:
                author = m.group(1).strip()

        # awards: look for award badge text on the page
        for m in re.finditer(r'(?:award|won|winner|nominee|longlist|shortlist)[^<>]{0,120}', html, re.IGNORECASE):
            text = re.sub(r"<[^>]+>", " ", m.group(0))
            text = " ".join(text.split())
            if text and text not in awards:
                awards.append(text)
        awards = awards[:5]

    if not title:
        # Cloudflare blocked the page; fall back to the search index
        title = _lookup_via_cse(bot, "site:app.thestorygraph.com {0}".format(book_id))
        title = _clean_title(title)

    if not title or title.lower() in ("book not found", "page not found", "not found"):
        return  # couldn't resolve anything; stay silent

    parts = [color(title, "magenta")]
    if author:
        parts.append(color("by {0}".format(author), "lightcyan"))
    if awards:
        award_text = ", ".join(awards) if len(awards) == 1 else "{0} awards/nods".format(len(awards))
        parts.append(color("[{0}]".format(award_text), "orange"))

    line.reply(" ".join(parts))