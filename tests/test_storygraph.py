import re
import unittest
from unittest import mock

import bot.response
from bot.line import Line

import responses.storygraph as sg

BOOK_ID = "12345678-1234-1234-1234-abcdefabcdef"
OTHER_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

META_HTML = """
<html><head><title>Kindred | Octavia Butler | User Review</title>
<meta property="og:title" content="Kindred">
<meta property="og:description" content="A novel by Octavia E. Butler, won the Hugo Award.">
<meta name="author" content="Octavia E. Butler">
</head><body><h1>Kindred</h1></body></html>
"""

NO_META_HTML = """
<html><head><title>Page Not Found</title></head><body>nothing</body></html>
"""

CHALLENGE_HTML = """<html><head><title>Just a moment...</title></head><body></body></html>"""

AWARD_HTML = """
<html><head><title>Parable of the Sower</title></head>
<body>
<p class="award">Winner of the Hugo Award</p>
<p>Nominated for the Nebula Award in 1993</p>
</body></html>
"""


class FakeBot:
    """Minimal bot stand-in: captures replies and stubs CSE lookups."""

    def __init__(self, cse_result=None):
        self.replies = []
        self.SECRETS = {"other": {"google_cse_id": "fake-cse-id"}}
        self._cse_result = cse_result
        self.google_search_service = mock.MagicMock()
        if cse_result is not None:
            self.google_search_service.cse.return_value.list.return_value \
                .execute.return_value = {"items": cse_result}
        else:
            self.google_search_service.cse.side_effect = Exception("no CSE in tests")


class FakeLine:
    """Minimal line stand-in with the same link_match group layout as Line."""

    def __init__(self, page):
        self._page = page
        self.link_match = mock.MagicMock()
        self.link_match.group.side_effect = (
            lambda n: [None, "", "https", "app.thestorygraph.com", page, ""][n]
        )
        self.replies = []

    def reply(self, text):
        self.replies.append(text)


def make_line(url_path):
    line = mock.MagicMock()
    line.link_match.group.side_effect = lambda n: [
        None, "", "https", "app.thestorygraph.com", url_path, ""
    ][n]
    line.replies = []
    line.reply.side_effect = line.replies.append
    return line


class TestExtractBookId(unittest.TestCase):
    def test_books_path(self):
        self.assertEqual(sg._extract_book_id("/books/" + BOOK_ID), BOOK_ID)

    def test_review_path(self):
        self.assertEqual(sg._extract_book_id("/review/" + BOOK_ID), BOOK_ID)

    def test_query_param(self):
        self.assertEqual(sg._extract_book_id("/search?book_id=" + BOOK_ID), BOOK_ID)

    def test_uppercase_id(self):
        upper = BOOK_ID.upper()
        self.assertEqual(sg._extract_book_id("/books/" + upper), upper)

    def test_no_id(self):
        self.assertIsNone(sg._extract_book_id("/settings/profile"))

    def test_short_id_rejected(self):
        self.assertIsNone(sg._extract_book_id("/books/12345"))


class TestMetaParser(unittest.TestCase):
    def test_title_and_meta(self):
        p = sg._MetaParser()
        p.feed(META_HTML)
        self.assertEqual(p.title, "Kindred | Octavia Butler | User Review")
        self.assertEqual(p.meta.get("og:title"), "Kindred")
        self.assertEqual(p.meta.get("og:description").startswith("A novel by"), True)

    def test_empty_page(self):
        p = sg._MetaParser()
        p.feed("<html></html>")
        self.assertIsNone(p.title)
        self.assertEqual(p.meta, {})


class TestCleanTitle(unittest.TestCase):
    def test_strips_suffix(self):
        self.assertEqual(sg._clean_title("Kindred | Butler | StoryGraph"), "Kindred")

    def test_none(self):
        self.assertIsNone(sg._clean_title(None))

    def test_empty(self):
        self.assertIsNone(sg._clean_title("   "))


class TestFetchPage(unittest.TestCase):
    def test_success(self):
        resp = mock.MagicMock(status_code=200, text=META_HTML)
        with mock.patch.object(sg.requests, "get", return_value=resp):
            self.assertEqual(sg._fetch_page("https://app.thestorygraph.com"), META_HTML)

    def test_cloudflare_challenge_returns_none(self):
        resp = mock.MagicMock(status_code=200, text=CHALLENGE_HTML)
        with mock.patch.object(sg.requests, "get", return_value=resp):
            self.assertIsNone(sg._fetch_page("https://app.thestorygraph.com"))

    def test_http_error(self):
        resp = mock.MagicMock(status_code=403, text="forbidden")
        with mock.patch.object(sg.requests, "get", return_value=resp):
            self.assertIsNone(sg._fetch_page("https://app.thestorygraph.com"))

    def test_network_error(self):
        with mock.patch.object(sg.requests, "get", side_effect=Exception("timeout")):
            self.assertIsNone(sg._fetch_page("https://app.thestorygraph.com"))


class TestStorygraphResponse(unittest.TestCase):
    def setUp(self):
        # Make sure the plugin is registered (the decorator populates
        # the global responses dict when the module is exec'd/imported).
        self.responses = bot.response.reload_responses()

    def test_registered(self):
        self.assertIn("app.thestorygraph.com", self.responses)

    def test_expands_with_title_author(self):
        bot = FakeBot()
        line = make_line("/books/" + BOOK_ID)
        with mock.patch.object(sg.requests, "get",
                               return_value=mock.MagicMock(status_code=200, text=META_HTML)):
            sg.storygraph(bot, line)
        self.assertEqual(len(line.replies), 1)
        reply = line.replies[0]
        self.assertIn("Kindred", reply)
        self.assertIn("Octavia E. Butler", reply)

    def test_no_reply_for_invalid_url(self):
        bot = FakeBot()
        line = make_line("/settings/profile")
        with mock.patch.object(sg.requests, "get") as get:
            sg.storygraph(bot, line)
        self.assertEqual(line.replies, [])
        get.assert_not_called()

    def test_no_reply_when_not_found_page(self):
        bot = FakeBot(cse_result=None)  # CSE lookup will fail too
        line = make_line("/books/" + OTHER_ID)
        with mock.patch.object(sg.requests, "get",
                               return_value=mock.MagicMock(status_code=200, text=NO_META_HTML)):
            sg.storygraph(bot, line)
        self.assertEqual(line.replies, [])

    def test_cse_fallback_when_blocked(self):
        bot = FakeBot(cse_result=[{"title": "Wild Seed | Octavia Butler | StoryGraph"}])
        line = make_line("/books/" + BOOK_ID)
        with mock.patch.object(sg.requests, "get",
                               return_value=mock.MagicMock(status_code=403, text="Just a moment")):
            sg.storygraph(bot, line)
        self.assertEqual(len(line.replies), 1)
        # CSE provides the title; without page HTML there is no author metadata,
        # so asserting the title is enough here.
        self.assertIn("Wild Seed", line.replies[0])

    def test_awards_scraped(self):
        bot = FakeBot()
        line = make_line("/books/" + BOOK_ID)
        with mock.patch.object(sg.requests, "get",
                               return_value=mock.MagicMock(status_code=200, text=AWARD_HTML)):
            sg.storygraph(bot, line)
        self.assertEqual(len(line.replies), 1)
        self.assertIn("award", line.replies[0].lower())

    def test_real_line_end_to_end(self):
        # Uses the actual Line class so we know LINK_REGEX parses these URLs
        l = Line("dummy conn", ":caboose!caboose@host PRIVMSG #caboose :look at this https://app.thestorygraph.com/books/" + BOOK_ID)
        l.parse_line("!")
        self.assertIsNotNone(l.link_match)
        self.assertEqual(l.link_match.group(3), "app.thestorygraph.com")
        bot = FakeBot()
        l.conn = mock.MagicMock()
        with mock.patch.object(sg.requests, "get",
                               return_value=mock.MagicMock(status_code=200, text=META_HTML)):
            sg.storygraph(bot, l)
        l.conn.privmsg.assert_called_once()
        sent = l.conn.privmsg.call_args[0][1]
        self.assertIn("Kindred", sent)


if __name__ == "__main__":
    unittest.main()
