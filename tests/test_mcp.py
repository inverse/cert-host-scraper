"""Tests for the MCP server."""

from __future__ import annotations

import json
from unittest import TestCase
from unittest.mock import Mock, patch

from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from cert_host_scraper.mcp_server import (
    _list_certificates,
    _search_certificates,
    create_server,
)
from cert_host_scraper.prober_error import ProbeStatus
from cert_host_scraper.scraper import UrlResult


def create_mock_provider(urls: list[str]):
    """Create a mock provider that returns URLs."""
    provider = Mock()
    provider.fetch_urls.return_value = urls
    return provider


class TestSearchCertificates(TestCase):
    """Tests for search_certificates tool."""

    def test_search_certificates_success(self):
        """Test successful search with probed results."""
        with (
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {
                    "crt.sh": Mock(
                        return_value=create_mock_provider(
                            ["https://example.com", "https://www.example.com"]
                        )
                    )
                },
            ),
            patch("cert_host_scraper.mcp_server.process_urls") as mock_process_urls,
        ):
            mock_process_urls.return_value = [
                UrlResult("https://example.com", 200, None),
                UrlResult("https://www.example.com", 403, None),
            ]

            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
                timeout=2,
                batch_size=10,
            )

            result_json = json.loads(result)
            self.assertEqual(len(result_json["results"]), 2)
            self.assertEqual(result_json["results"][0]["status_code"], 200)
            self.assertEqual(result_json["results"][1]["status_code"], 403)
            self.assertIn("Probed 2 URLs", result_json["summary"])

    def test_search_certificates_normalises_domain_and_skips_wildcards(self):
        """Domain is stripped like the CLI; real provider drops wildcards by default."""
        rows = [
            {"common_name": "*.example.com", "name_value": ""},
            {"common_name": "example.com", "name_value": ""},
        ]
        with (
            patch(
                "cert_host_scraper.providers.CrtSh.fetch_site", return_value=rows
            ) as mock_site,
            patch(
                "cert_host_scraper.scraper.fetch_site_information",
                return_value=(200, None),
            ) as mock_fetch,
        ):
            result = json.loads(
                _search_certificates(
                    domain="https://www.example.com", provider="crt.sh"
                )
            )
        self.assertEqual([r["url"] for r in result["results"]], ["https://example.com"])
        mock_fetch.assert_called_once_with("https://example.com", 2)
        mock_site.assert_called_once_with("example.com")

    def test_search_certificates_with_error(self):
        """Test search with probe errors."""
        with (
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {
                    "crt.sh": Mock(
                        return_value=create_mock_provider(["https://example.com"])
                    )
                },
            ),
            patch("cert_host_scraper.mcp_server.process_urls") as mock_process_urls,
        ):
            mock_process_urls.return_value = [
                UrlResult("https://example.com", -1, ProbeStatus.TIMEOUT),
            ]

            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertEqual(result_json["results"][0]["probe_error"], "timeout")

    def test_search_certificates_no_urls(self):
        """Test search when no URLs are found."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(return_value=create_mock_provider([]))},
        ):
            result = _search_certificates(
                domain="nonexistent.example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertEqual(result_json["results"], [])
            self.assertIn("No URLs found", result_json["summary"])

    def test_search_certificates_invalid_provider(self):
        """Test search with invalid provider."""
        result = _search_certificates(
            domain="example.com",
            provider="invalid_provider",
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("Unknown provider", result_json["error"])

    def test_search_certificates_filter_status(self):
        """Test search with status code filter."""
        with (
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {
                    "crt.sh": Mock(
                        return_value=create_mock_provider(
                            ["https://example.com", "https://www.example.com"]
                        )
                    )
                },
            ),
            patch("cert_host_scraper.mcp_server.process_urls") as mock_process_urls,
        ):
            mock_process_urls.return_value = [
                UrlResult("https://example.com", 200, None),
                UrlResult("https://www.example.com", 403, None),
            ]

            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
                filter_status=200,
            )

            result_json = json.loads(result)
            self.assertEqual(len(result_json["results"]), 1)
            self.assertEqual(result_json["results"][0]["status_code"], 200)

    def test_search_certificates_filter_error(self):
        """Test search with error filter."""
        with (
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {
                    "crt.sh": Mock(
                        return_value=create_mock_provider(
                            ["https://example.com", "https://www.example.com"]
                        )
                    )
                },
            ),
            patch("cert_host_scraper.mcp_server.process_urls") as mock_process_urls,
        ):
            mock_process_urls.return_value = [
                UrlResult("https://example.com", -1, ProbeStatus.TIMEOUT),
                UrlResult("https://www.example.com", 200, None),
            ]

            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
                filter_error="timeout",
            )

            result_json = json.loads(result)
            self.assertEqual(len(result_json["results"]), 1)
            self.assertEqual(result_json["results"][0]["probe_error"], "timeout")

    def test_search_certificates_exception_handling(self):
        """Test search with exception handling."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(side_effect=ValueError("Test error"))},
        ):
            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertIn("error", result_json)
            self.assertEqual(result_json["results"], [])

    def test_search_certificates_empty_domain(self):
        """Test search with empty domain."""
        result = _search_certificates(
            domain="",
            provider="crt.sh",
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("Domain is required", result_json["error"])
        self.assertEqual(result_json["results"], [])

    def test_search_certificates_timeout_zero(self):
        """Test search with timeout set to 0."""
        result = _search_certificates(
            domain="example.com",
            provider="crt.sh",
            timeout=0,
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("timeout and batch_size must be at least 1", result_json["error"])
        self.assertEqual(result_json["results"], [])

    def test_search_certificates_batch_size_zero(self):
        """Test search with batch_size set to 0."""
        result = _search_certificates(
            domain="example.com",
            provider="crt.sh",
            batch_size=0,
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("timeout and batch_size must be at least 1", result_json["error"])
        self.assertEqual(result_json["results"], [])

    def test_search_certificates_provider_init_error(self):
        """Test search with provider initialization error."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(side_effect=RuntimeError("Connection failed"))},
        ):
            result = _search_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertIn("error", result_json)
            self.assertIn("Failed to initialize provider", result_json["error"])
            self.assertEqual(result_json["results"], [])

    def test_search_certificates_logs_domain_and_provider(self):
        """Test that search logs domain and provider at start."""
        with (
            patch("cert_host_scraper.mcp_server.logger") as mock_logger,
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {"crt.sh": Mock(return_value=create_mock_provider([]))},
            ),
        ):
            _search_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            # Verify logger.info was called
            mock_logger.info.assert_called()
            call_args = str(mock_logger.info.call_args)
            self.assertIn("example.com", call_args)
            self.assertIn("crt.sh", call_args)

    def test_search_certificates_logs_validation_warning(self):
        """Test that search logs warning for empty domain."""
        with patch("cert_host_scraper.mcp_server.logger") as mock_logger:
            _search_certificates(
                domain="",
                provider="crt.sh",
            )

            # Verify logger.warning was called for empty domain
            mock_logger.warning.assert_called()


class TestListCertificates(TestCase):
    """Tests for list_certificates tool."""

    def test_list_certificates_success(self):
        """Test successful list of URLs."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {
                "crt.sh": Mock(
                    return_value=create_mock_provider(
                        ["https://example.com", "https://www.example.com"]
                    )
                )
            },
        ):
            result = _list_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertEqual(len(result_json["urls"]), 2)
            self.assertIn("https://example.com", result_json["urls"])

    def test_list_certificates_with_strip(self):
        """Test list with protocol stripping."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {
                "crt.sh": Mock(
                    return_value=create_mock_provider(
                        ["https://example.com", "https://www.example.com"]
                    )
                )
            },
        ):
            result = _list_certificates(
                domain="example.com",
                provider="crt.sh",
                strip=True,
            )

            result_json = json.loads(result)
            self.assertEqual(result_json["urls"], ["example.com", "www.example.com"])

    def test_list_certificates_strip_dedupes(self):
        """Strip removes only the scheme, then dedupes and sorts."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {
                "crt.sh": Mock(
                    return_value=create_mock_provider(
                        [
                            "https://b.example.com",
                            "https://a.example.com",
                            "https://b.example.com",
                        ]
                    )
                )
            },
        ):
            result = json.loads(
                _list_certificates(domain="example.com", provider="crt.sh", strip=True)
            )
            self.assertEqual(result["urls"], ["a.example.com", "b.example.com"])

    def test_list_certificates_normalises_domain_and_cleans_by_default(self):
        """Input domain is stripped like the CLI and wildcards are cleaned by default."""
        provider = create_mock_provider([])
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(return_value=provider)},
        ):
            _list_certificates(domain="https://www.example.com", provider="crt.sh")
        domain, options = provider.fetch_urls.call_args.args
        self.assertEqual(domain, "example.com")
        self.assertTrue(options.clean)

    def test_list_certificates_invalid_provider(self):
        """Test list with invalid provider."""
        result = _list_certificates(
            domain="example.com",
            provider="invalid_provider",
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("Unknown provider", result_json["error"])

    def test_list_certificates_no_urls(self):
        """Test list when no URLs are found."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(return_value=create_mock_provider([]))},
        ):
            result = _list_certificates(
                domain="nonexistent.example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertEqual(result_json["urls"], [])

    def test_list_certificates_exception_handling(self):
        """Test list with exception handling."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(side_effect=ValueError("Test error"))},
        ):
            result = _list_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertIn("error", result_json)
            self.assertEqual(result_json["urls"], [])

    def test_list_certificates_empty_domain(self):
        """Test list with empty domain."""
        result = _list_certificates(
            domain="",
            provider="crt.sh",
        )

        result_json = json.loads(result)
        self.assertIn("error", result_json)
        self.assertIn("Domain is required", result_json["error"])
        self.assertEqual(result_json["urls"], [])

    def test_list_certificates_provider_init_error(self):
        """Test list with provider initialization error."""
        with patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {"crt.sh": Mock(side_effect=RuntimeError("Connection failed"))},
        ):
            result = _list_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            result_json = json.loads(result)
            self.assertIn("error", result_json)
            self.assertIn("Failed to initialize provider", result_json["error"])
            self.assertEqual(result_json["urls"], [])

    def test_list_certificates_logs_domain_and_provider(self):
        """Test that list logs domain and provider at start."""
        with (
            patch("cert_host_scraper.mcp_server.logger") as mock_logger,
            patch(
                "cert_host_scraper.mcp_server.PROVIDERS",
                {"crt.sh": Mock(return_value=create_mock_provider([]))},
            ),
        ):
            _list_certificates(
                domain="example.com",
                provider="crt.sh",
            )

            # Verify logger.info was called
            mock_logger.info.assert_called()
            call_args = str(mock_logger.info.call_args)
            self.assertIn("example.com", call_args)
            self.assertIn("crt.sh", call_args)

    def test_list_certificates_logs_validation_warning(self):
        """Test that list logs warning for empty domain."""
        with patch("cert_host_scraper.mcp_server.logger") as mock_logger:
            _list_certificates(
                domain="",
                provider="crt.sh",
            )

            # Verify logger.warning was called for empty domain
            mock_logger.warning.assert_called()


class TestServerCreation(TestCase):
    """Tests for server creation."""

    def test_create_server(self):
        """Test that server is created successfully."""
        server = create_server()
        self.assertIsNotNone(server)
        self.assertEqual(server.name, "cert-host-scraper")


async def _call(name: str, arguments: dict) -> dict:
    async with create_connected_server_and_client_session(create_server()) as client:
        result = await client.call_tool(name, arguments)
    content = result.content[0]
    assert isinstance(content, TextContent)
    return json.loads(content.text)


async def test_server_lists_tools():
    async with create_connected_server_and_client_session(create_server()) as client:
        tools = await client.list_tools()
    assert {t.name for t in tools.tools} == {"search_certificates", "list_certificates"}


async def test_server_search_certificates_runs_inside_event_loop():
    with (
        patch(
            "cert_host_scraper.mcp_server.PROVIDERS",
            {
                "crt.sh": Mock(
                    return_value=create_mock_provider(["https://example.com"])
                )
            },
        ),
        patch(
            "cert_host_scraper.scraper.fetch_site_information",
            return_value=(200, None),
        ),
    ):
        result = await _call(
            "search_certificates", {"domain": "example.com", "provider": "crt.sh"}
        )
    assert "error" not in result
    assert result["results"] == [
        {"url": "https://example.com", "status_code": 200, "probe_error": None}
    ]
