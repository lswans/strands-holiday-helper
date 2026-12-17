from coach.links import LinkChecker

DP = "https://www.amazon.com/dp/"


def allowed(url: str) -> bool:
    return url.startswith(DP)


def checker(responses, is_public=lambda host: True):
    """`responses` maps a URL to (status, Location, body)."""
    calls: list[str] = []

    def fetch(url):
        calls.append(url)
        return responses[url]

    return LinkChecker(fetch=fetch, is_public=is_public), calls


def test_a_removed_amazon_product_is_dead():
    c, _ = checker({DP + "B0FG14C6RC": (404, None, b"<a href='/dogsofamazon'>")})
    assert c.check(DP + "B0FG14C6RC", allowed) == "dead"


def test_a_live_product_is_live():
    c, _ = checker({DP + "B07CPJF2BG": (200, None, b"<span id='productTitle'>Braun</span>")})
    assert c.check(DP + "B07CPJF2BG", allowed) == "live"


def test_a_soft_404_page_with_status_200_is_dead():
    c, _ = checker({DP + "X": (200, None, b"... dogsofamazon ...")})
    assert c.check(DP + "X", allowed) == "dead"


def test_bot_blocks_and_errors_keep_the_link():
    c, _ = checker({DP + "A": (503, None, b"captcha"), DP + "B": (403, None, b"")})
    assert c.check(DP + "A", allowed) == "unknown"
    assert c.check(DP + "B", allowed) == "unknown"

    def boom(url):
        raise TimeoutError

    assert LinkChecker(fetch=boom, is_public=lambda h: True).check(DP + "C", allowed) == "unknown"


def test_redirects_follow_only_product_pages_on_the_same_retailer():
    c, calls = checker({
        DP + "OLD": (301, "/dp/NEW", b""),
        DP + "NEW": (200, None, b"productTitle"),
    })
    assert c.check(DP + "OLD", allowed) == "live"
    assert calls == [DP + "OLD", DP + "NEW"]

    c, _ = checker({DP + "GONE": (302, "https://www.amazon.com/", b"")})
    assert c.check(DP + "GONE", allowed) == "dead"  # bounced to the home page

    c, calls = checker({DP + "AWAY": (302, "https://elsewhere.example/x", b"")})
    assert c.check(DP + "AWAY", allowed) == "unknown" and calls == [DP + "AWAY"]


def test_private_addresses_are_never_fetched():
    c, calls = checker({}, is_public=lambda host: False)
    assert c.check(DP + "X", allowed) == "unknown"
    assert calls == []


def test_results_are_cached():
    c, calls = checker({DP + "A": (200, None, b"ok")})
    c.check(DP + "A", allowed)
    c.check(DP + "A", allowed)
    assert calls == [DP + "A"]


def test_filter_live_checks_many_links():
    c, _ = checker({DP + "A": (200, None, b"ok"), DP + "B": (404, None, b"")})
    assert c.filter_live([DP + "A", DP + "B"], allowed) == {DP + "A": "live", DP + "B": "dead"}