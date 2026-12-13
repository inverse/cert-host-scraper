from unittest import TestCase

from cert_host_scraper.utils import strip_url


class TestStripUrl(TestCase):
    def test_strip_protocol_and_www(self):
        self.assertEqual("example.com", strip_url("https://www.example.com"))

    def test_strip_protocol(self):
        self.assertEqual("example.com", strip_url("https://example.com"))

    def test_strip_www(self):
        self.assertEqual("example.com", strip_url("www.example.com"))

    def test_strip_path(self):
        self.assertEqual("example.com", strip_url("example.com/"))
        self.assertEqual("example.com", strip_url("example.com/hello"))

    def test_keeps_www2_subdomain(self):
        self.assertEqual("www2.example.com", strip_url("https://www2.example.com"))

    def test_case_insensitive_scheme_and_www(self):
        self.assertEqual("Example.COM", strip_url("HTTPS://WWW.Example.COM/Path?q=1"))

    def test_raises_on_empty_domain(self):
        with self.assertRaises(ValueError):
            strip_url("")

    def test_raises_on_whitespace_only_domain(self):
        # "/" → empty after split
        with self.assertRaises(ValueError):
            strip_url("/")

    def test_raises_on_www_only_domain(self):
        with self.assertRaises(ValueError):
            strip_url("www.")
