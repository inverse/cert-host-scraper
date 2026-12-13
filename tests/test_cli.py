import json
import logging
import re
from unittest import TestCase
from unittest.mock import Mock, patch

from click.testing import CliRunner
from requests import RequestException

from cert_host_scraper import __version__
from cert_host_scraper.cli import cli, list_urls, search
from cert_host_scraper.prober_error import ProbeStatus
from cert_host_scraper.scraper import UrlResult

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def plain(output: str) -> str:
    """Drop rich's styling so assertions match the text a user reads."""
    return ANSI.sub("", output)


class TestVersion(TestCase):
    def test_version(self):
        runner = CliRunner()
        result = runner.invoke(cli, ["--version"])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.output, f"{__version__}\n")


class TestSearch(TestCase):
    def test_search_no_args(self):
        runner = CliRunner()
        result = runner.invoke(search)
        self.assertEqual(result.exit_code, 2)

    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_network_error(self, mock_fetch_urls: Mock):
        mock_fetch_urls.side_effect = RequestException()
        runner = CliRunner()
        result = runner.invoke(search, ["example.com"])
        self.assertEqual(result.exit_code, 1)

    def test_search_result_wrong(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--result", "xyz"])
        self.assertEqual(result.exit_code, 2)

    def test_search_lower_invalid_result(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--result", "99"])
        self.assertEqual(result.exit_code, 2)

    def test_search_upper_invalid_result(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--result", "600"])
        self.assertEqual(result.exit_code, 2)

    def test_search_result_keyword_unknown(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--result", "frobnicate"])
        self.assertEqual(result.exit_code, 2)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_result_uppercase_keyword(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        """Uppercase 'TIMEOUT' is accepted and filters like the lowercase form."""
        runner = CliRunner()
        mock_fetch_urls.return_value = [
            "https://example-200.com",
            "https://example-error.com",
        ]
        mock_process_urls.return_value = [
            UrlResult("https://example-200.com", 200),
            UrlResult("https://example-error.com", -1, ProbeStatus.TIMEOUT),
        ]

        result = runner.invoke(
            search, ["example.com", "--result", "TIMEOUT", "--output", "json"]
        )

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            [
                {
                    "url": "https://example-error.com",
                    "status_code": -1,
                    "probe_error": "timeout",
                }
            ],
            json.loads(result.output),
        )

    def test_invalid_output(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--output", "csv"])
        self.assertEqual(result.exit_code, 2)

    def test_search_timeout_zero(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--timeout", "0"])
        self.assertEqual(result.exit_code, 2)

    def test_search_batch_size_zero(self):
        runner = CliRunner()
        result = runner.invoke(search, ["example.com", "--batch-size", "0"])
        self.assertEqual(result.exit_code, 2)


class TestSearchSuccess(TestCase):
    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_table_output(self, mock_fetch_urls: Mock, mock_process_urls: Mock):
        runner = CliRunner()
        urls = [
            "https://example-200.com",
            "https://example-404.com",
            "https://example-error.com",
        ]
        mock_fetch_urls.return_value = urls

        mock_process_urls.return_value = [
            UrlResult("https://example-200.com", 200),
            UrlResult("https://example-404.com", 404),
            UrlResult("https://example-error.com", -1),
        ]

        result = runner.invoke(search, ["example.com", "--output", "table"])

        self.assertEqual(result.exit_code, 0)

        output = plain(result.output)
        self.assertIn("example.com", output)
        self.assertIn("URL", output)
        self.assertIn("Status", output)
        self.assertIn("Reason", output)
        self.assertIn("https://example-200.com", output)
        self.assertIn("200", output)
        self.assertIn("https://example-404.com", output)
        self.assertIn("404", output)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_sorts_failures_first(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        runner = CliRunner()
        mock_fetch_urls.return_value = [
            "https://a.com",
            "https://b.com",
            "https://c.com",
            "https://d.com",
        ]
        mock_process_urls.return_value = [
            UrlResult("https://a.com", 200),
            UrlResult("https://b.com", 404),
            UrlResult("https://c.com", -1, ProbeStatus.DNS_ERROR),
            UrlResult("https://d.com", 308),
        ]

        result = runner.invoke(search, ["example.com", "--output", "table"])

        self.assertEqual(result.exit_code, 0)
        output = plain(result.output)
        order = [output.index(u) for u in ("c.com", "a.com", "d.com", "b.com")]
        self.assertEqual(sorted(order), order)
        self.assertIn("1 ok", output)
        self.assertIn("1 redirect", output)
        self.assertIn("1 error", output)
        self.assertIn("1 failed", output)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_table_output_probe_error(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        runner = CliRunner()
        mock_fetch_urls.return_value = ["https://example-error.com"]
        mock_process_urls.return_value = [
            UrlResult("https://example-error.com", -1, ProbeStatus.DNS_ERROR),
        ]

        result = runner.invoke(search, ["example.com", "--output", "table"])

        self.assertEqual(result.exit_code, 0)
        output = plain(result.output)
        self.assertIn("https://example-error.com", output)
        self.assertIn("DNS lookup failed", output)
        self.assertIn("1 failed", output)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_json_output(self, mock_fetch_urls: Mock, mock_process_urls: Mock):
        runner = CliRunner()
        urls = ["https://example-200.com", "https://example-404.com"]
        mock_fetch_urls.return_value = urls

        mock_process_urls.return_value = [
            UrlResult("https://example-200.com", 200),
            UrlResult("https://example-404.com", 404),
        ]

        result = runner.invoke(search, ["example.com", "--output", "json"])

        self.assertEqual(result.exit_code, 0)
        expected_json = [
            {
                "url": "https://example-200.com",
                "status_code": 200,
                "probe_error": None,
            },
            {
                "url": "https://example-404.com",
                "status_code": 404,
                "probe_error": None,
            },
        ]
        output_json = json.loads(result.output)
        self.assertCountEqual(output_json, expected_json)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_json_output_probe_error_wire_value(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        runner = CliRunner()
        mock_fetch_urls.return_value = ["https://example-error.com"]
        mock_process_urls.return_value = [
            UrlResult("https://example-error.com", -1, ProbeStatus.DNS_ERROR),
        ]

        result = runner.invoke(search, ["example.com", "--output", "json"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            [
                {
                    "url": "https://example-error.com",
                    "status_code": -1,
                    "probe_error": ProbeStatus.DNS_ERROR.value,
                }
            ],
            json.loads(result.output),
        )

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_result_200(self, mock_fetch_urls: Mock, mock_process_urls: Mock):
        runner = CliRunner()
        urls = [
            "https://example-200.com",
            "https://example-404.com",
            "https://example-error.com",
        ]
        mock_fetch_urls.return_value = urls

        mock_process_urls.return_value = [
            UrlResult("https://example-200.com", 200),
            UrlResult("https://example-404.com", 404),
            UrlResult("https://example-error.com", -1),
        ]

        result = runner.invoke(
            search, ["example.com", "--result", "200", "--output", "json"]
        )

        self.assertEqual(result.exit_code, 0)
        expected_json = [
            {
                "url": "https://example-200.com",
                "status_code": 200,
                "probe_error": None,
            },
        ]
        output_json = json.loads(result.output)
        self.assertCountEqual(output_json, expected_json)

    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_search_result_keyword_timeout(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        runner = CliRunner()
        mock_fetch_urls.return_value = [
            "https://example-200.com",
            "https://example-error.com",
        ]
        mock_process_urls.return_value = [
            UrlResult("https://example-200.com", 200),
            UrlResult("https://example-error.com", -1, ProbeStatus.TIMEOUT),
        ]

        result = runner.invoke(
            search, ["example.com", "--result", "timeout", "--output", "json"]
        )

        self.assertEqual(result.exit_code, 0)
        output_json = json.loads(result.output)
        self.assertEqual(len(output_json), 1)
        self.assertEqual(output_json[0]["url"], "https://example-error.com")
        self.assertEqual(output_json[0]["probe_error"], "timeout")


class TestList(TestCase):
    @patch("cert_host_scraper.cli.process_urls")
    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_list_text_sorted_without_probing(
        self, mock_fetch_urls: Mock, mock_process_urls: Mock
    ):
        mock_fetch_urls.return_value = ["https://b.com", "https://a.com"]
        result = CliRunner().invoke(list_urls, ["https://www.example.com"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "https://a.com\nhttps://b.com\n")
        self.assertEqual(mock_fetch_urls.call_args.args[0], "example.com")
        mock_process_urls.assert_not_called()

    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_list_json(self, mock_fetch_urls: Mock):
        mock_fetch_urls.return_value = ["https://b.com", "https://a.com"]
        result = CliRunner().invoke(list_urls, ["example.com", "--output", "json"])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(json.loads(result.output), ["https://a.com", "https://b.com"])

    @patch("cert_host_scraper.providers.Provider.fetch_urls")
    def test_list_network_error(self, mock_fetch_urls: Mock):
        mock_fetch_urls.side_effect = RequestException()
        result = CliRunner().invoke(list_urls, ["example.com"])
        self.assertEqual(result.exit_code, 1)


class TestCliGroup(TestCase):
    """Cover the cli() group callback path via --debug."""

    @patch("cert_host_scraper.providers.CertKit.fetch_site")
    def test_cli_with_debug(self, mock_fetch_site: Mock):
        """Verify that --debug flag enables debug-level logging output."""
        mock_fetch_site.return_value = []
        root = logging.getLogger()

        # Save original state for cleanup
        original_handlers = root.handlers[:]
        original_level = root.level

        # Remove existing handlers to test handler creation
        for handler in root.handlers[:]:
            root.removeHandler(handler)

        def restore_logging():
            """Restore original logging state and clean up any handlers added by CLI."""
            # Remove any handlers the CLI added (bound to closed stream)
            for handler in root.handlers[:]:
                if handler not in original_handlers:
                    root.removeHandler(handler)
            # Restore original handlers and level
            for handler in original_handlers:
                root.addHandler(handler)
            root.setLevel(original_level)

        self.addCleanup(restore_logging)

        runner = CliRunner()
        result = runner.invoke(cli, ["--debug", "search", "example.com"])
        self.assertEqual(result.exit_code, 0)
        # Debug message should appear in output when --debug is used
        self.assertIn("Found 0 results for example.com", result.output)
