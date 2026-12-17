import logging
import re
from html.parser import HTMLParser

import requests

from bot.response import response
from bot.colors import color

logger = logging.getLogger("log")

UA = "Mozilla/5.0 (compatible; caboose-irc-bot)"

# matches /books/<uuid>, /book/<uuid>, /booksearch?book_id=<uuid>
# (/review/<uuid> is deliberately excluded: that UUID identifies the review,
# not the book.)
SG_ID_RE = re.compile(
    r"/books?/([a-f0-9\-]{36})"
    r"|book_id=([a-f0-9\-]{36})",
    re.IGNORECASE,
)

# Text nodes inside these elements are never award text (and <title> is
# handled separately).
_SKIP_TEXT_TAGS = {"script", "style", "noscript", "head", "title", "svg", "nav", "a", "button"}

_AWARD_RE = re.compile(
    r"\b(?:awards?|winner|won|nominee|nominated|longlist(?:ed)?|shortlist(?:ed)?)\b",
    re.IGNORECASE,
)
_AWARD_MAX_LEN = 120

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _irc_safe(text):
    """Strip control chars (CR/LF especially) and collapse whitespace so
    scraped text can't break out of a single PRIVMSG."""
    if not text:
        return text
    return " ".join(_CONTROL_RE.sub(" ", text).split())


def _extract_book_id(page):
    """Pull a book UUID out of a StoryGraph URL path/query."""
    m = SG_ID_RE.search(page)
    if not m:
        return None
    return next((g for g in m.groups() if g), None)


class _MetaParser(HTMLParser):
    """Grab the document <title>, og:/twitter: meta tags, and visible text
    nodes from an HTML page."""

    def __init__(self):
        super().__init__()
        self.title = None
        self.meta = {}
        self.text_nodes = []
        self._in_title = False
        self._title_done = False
        self._skip_depth = {}

    def _skipping(self, tag=None):
        if tag is not None:
            return self._skip_depth.get(tag, 0) > 0
        return any(self._skip_depth.values())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title" and not self._title_done and not self._skipping("svg"):
            # only the first document title; <title> inside inline SVG icons
            # is an icon label, not the page title
            self._in_title = True
        elif tag == "meta":
            key = attrs.get("property") or attrs.get("name")
            content = attrs.get("content")
            if key and content:
                key = key.lower()
                if key.startswith("og:") or key.startswith("twitter:") or key in ("title", "description", "author"):
                    self.meta[key] = content
        if tag in _SKIP_TEXT_TAGS:
            self._skip_depth[tag] = self._skip_depth.get(tag, 0) + 1

    def handle_endtag(self, tag):
        if tag == "title" and self._in_title:
            self._in_title = False
            self._title_done = True
        if tag in _SKIP_TEXT_TAGS and self._skip_depth.get(tag, 0) > 0:
            self._skip_depth[tag] -= 1

    def handle_data(self, data):
        if self._in_title:
            if data:
                self.title = (self.title or "") + data
            return
        if not self._skipping():
            text = " ".join(data.split())
            if text:
                self.text_nodes.append(text)


def _find_awards(text_nodes, limit=5):
    """Award/nomination lines from visible text nodes only (not attributes,
    scripts, nav links or meta descriptions)."""
    awards = []
    for text in text_nodes:
        if len(text) > _AWARD_MAX_LEN or len(text.split()) < 3:
            continue  # long blurbs and bare labels like "Awards" aren't badges
        if _AWARD_RE.search(text) and text not in awards:
            awards.append(text)
        if len(awards) >= limit:
            break
    return awards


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


def _lookup_via_cse(bot, book_id):
    """Use the bot's existing Google CSE to find the book title.

    Only trust a result that actually points at this book's page; otherwise
    we'd happily post "Sign In" or some other book's title.
    """
    try:
        cse_id = bot.SECRETS["other"]["google_cse_id"]
        query = "site:app.thestorygraph.com {0}".format(book_id)
        res = bot.google_search_service.cse().list(q=query, cx=cse_id, num=5).execute()
        for item in res.get("items", []):
            link = (item.get("link") or "").lower()
            if "/books/{0}".format(book_id.lower()) in link:
                return item.get("title")
    except Exception as e:
        logger.warning("storygraph: CSE lookup failed: {0}".format(e))
    return None


def _clean_title(raw):
    """Storygraph titles usually arrive like 'Title by Author | The StoryGraph'."""
    if not raw:
        return None
    raw = _irc_safe(raw.split("|")[0])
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
        author = _irc_safe(parser.meta.get("og:article:author") or parser.meta.get("author"))
        awards = _find_awards(parser.text_nodes)

    if not title:
        # Cloudflare blocked the page; fall back to the search index
        title = _clean_title(_lookup_via_cse(bot, book_id))

    if not title or title.lower() in ("book not found", "page not found", "not found"):
        return  # couldn't resolve anything; stay silent

    parts = [color(title, "magenta")]
    if author:
        parts.append(color("by {0}".format(author), "lightcyan"))
    if awards:
        award_text = _irc_safe(awards[0]) if len(awards) == 1 else "{0} awards/nods".format(len(awards))
        parts.append(color("[{0}]".format(award_text), "orange"))

    line.reply(" ".join(parts))
