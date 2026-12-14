"""Nothing leaves this device except to a public address, on a web port."""
from __future__ import annotations

import unittest

from intelligence.net.fetch import FetchRefused, fetch, page_title, strip_html
from intelligence.net.policy import NetworkRefused, check, check_redirect

PUBLIC = ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")


def public_resolver(host, *args, **kwargs):
    return [(2, 1, 6, "", (address, 0)) for address in PUBLIC]


def private_resolver(host, *args, **kwargs):
    return [(2, 1, 6, "", ("10.0.0.7", 0))]


def mixed_resolver(host, *args, **kwargs):
    return [(2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("127.0.0.1", 0))]


class PolicyTests(unittest.TestCase):
    def test_a_public_https_address_is_allowed(self) -> None:
        target = check("https://example.com/page", resolver=public_resolver)
        self.assertEqual(target.host, "example.com")
        self.assertEqual(target.port, 443)
        self.assertIn("93.184.216.34", target.addresses)

    def test_loopback_private_and_link_local_are_refused(self) -> None:
        for host in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.1.1", "::1", "0.0.0.0"):
            with self.subTest(host=host):
                with self.assertRaises(NetworkRefused):
                    check(f"http://{host}/", resolver=private_resolver)

    def test_a_name_that_resolves_to_any_private_address_is_refused(self) -> None:
        with self.assertRaises(NetworkRefused) as caught:
            check("https://mixed.example/", resolver=mixed_resolver)
        self.assertIn("127.0.0.1", str(caught.exception))

    def test_only_http_and_https_are_allowed(self) -> None:
        for url in ("file:///etc/passwd", "ftp://example.com/", "data:text/html,hi",
                    "javascript:alert(1)"):
            with self.subTest(url=url):
                with self.assertRaises(NetworkRefused):
                    check(url, resolver=public_resolver)

    def test_a_non_web_port_is_refused(self) -> None:
        with self.assertRaises(NetworkRefused):
            check("https://example.com:8080/", resolver=public_resolver)

    def test_a_redirect_into_a_private_address_is_refused(self) -> None:
        with self.assertRaises(NetworkRefused):
            check_redirect("https://example.com/", "http://127.0.0.1/admin",
                           resolver=private_resolver)

    def test_an_address_that_does_not_resolve_is_refused(self) -> None:
        def failing(host, *args, **kwargs):
            raise OSError("no dns")

        with self.assertRaises(NetworkRefused):
            check("https://nothing.invalid/", resolver=failing)


class FetchTests(unittest.TestCase):
    def test_markup_is_reduced_to_text_without_scripts(self) -> None:
        markup = ("<html><head><title>عنوان</title><style>body{}</style></head>"
                  "<body><script>steal()</script><p>مرحبا</p><p>ثاني</p></body></html>")
        self.assertEqual(page_title(markup), "عنوان")
        self.assertEqual(strip_html(markup), "عنوان\nمرحبا\nثاني")

    def test_a_private_address_never_reaches_the_opener(self) -> None:
        called = []

        def opener(request, timeout=None):
            called.append(request)
            raise AssertionError("the opener must not be called")

        with self.assertRaises(FetchRefused):
            fetch("http://127.0.0.1/", opener=opener, resolver=private_resolver)
        self.assertEqual(called, [])

    def test_a_non_text_response_is_refused(self) -> None:
        class Response:
            headers = {"Content-Type": "application/pdf"}

            def read(self, size=None):
                return b"%PDF"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with self.assertRaises(FetchRefused) as caught:
            fetch("https://example.com/a.pdf", opener=lambda request, timeout=None: Response(),
                  resolver=public_resolver)
        self.assertIn("not a readable page type", str(caught.exception))

    def test_the_body_is_capped(self) -> None:
        class Response:
            headers = {"Content-Type": "text/plain"}

            def read(self, size=None):
                return b"x" * (size or 0)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        page = fetch("https://example.com/", max_bytes=16,
                     opener=lambda request, timeout=None: Response(), resolver=public_resolver)
        self.assertTrue(page.truncated)
        self.assertEqual(len(page.text), 16)


if __name__ == "__main__":
    unittest.main()
