"""MCP server for cert-host-scraper."""

from __future__ import annotations

import json
import logging
from functools import partial
from typing import Any

import anyio
from mcp.server import MCPServer

from cert_host_scraper.providers import CertKit, CrtSh
from cert_host_scraper.scraper import Options, process_urls
from cert_host_scraper.utils import strip_url

logger = logging.getLogger(__name__)

# Map provider names to classes
PROVIDERS = {
    "crt.sh": CrtSh,
    "certkit.io": CertKit,
}


def _error_response(error: str, is_search: bool = True) -> str:
    """Create standardized error response JSON."""
    if is_search:
        return json.dumps({"error": error, "results": [], "summary": ""})
    return json.dumps({"error": error, "urls": []})


def _validate_params(domain: str, provider: str, is_search: bool = True) -> str | None:
    """Validate common parameters. Returns error JSON if invalid, None if valid."""
    if not domain:
        logger.warning("Domain validation failed: domain is empty")
        return _error_response("Domain is required", is_search)

    if provider not in PROVIDERS:
        logger.warning(f"Provider validation failed: unknown provider '{provider}'")
        return _error_response(
            f"Unknown provider: {provider}. Must be one of: {', '.join(PROVIDERS.keys())}",
            is_search,
        )

    return None


def _search_certificates(  # noqa: PLR0911
    domain: str,
    provider: str = "certkit.io",
    timeout: int = 2,
    batch_size: int = 10,
    filter_status: int | None = None,
    filter_error: str | None = None,
    clean: bool = True,
) -> str:
    """Search certificates and probe URLs."""
    logger.info(f"Searching certificates for domain={domain} with provider={provider}")

    # Validate parameters
    try:
        domain = strip_url(domain)
    except ValueError as e:
        return _error_response(str(e), is_search=True)

    error = _validate_params(domain, provider, is_search=True)
    if error:
        return error

    if timeout < 1 or batch_size < 1:
        return _error_response("timeout and batch_size must be at least 1")

    # Initialize provider
    try:
        provider_cls = PROVIDERS[provider]()
    except Exception as e:
        logger.error(f"Failed to initialize provider {provider}: {e}", exc_info=True)
        return json.dumps(
            {
                "error": f"Failed to initialize provider {provider}: {e}",
                "results": [],
                "summary": "",
            }
        )

    try:
        options = Options(timeout=timeout, clean=clean)

        # Fetch URLs from the provider
        urls = provider_cls.fetch_urls(domain, options)
        if not urls:
            return json.dumps(
                {
                    "results": [],
                    "summary": f"No URLs found for domain: {domain}",
                }
            )

        # Process URLs concurrently
        results = process_urls(urls, options, batch_size)

        # Apply filters
        filtered_results = results
        if filter_status is not None:
            filtered_results = [
                r for r in filtered_results if r.status_code == filter_status
            ]
        if filter_error is not None:
            filtered_results = [
                r
                for r in filtered_results
                if r.probe_error and r.probe_error.value == filter_error
            ]

        # Format results
        response_results = [
            {
                "url": r.url,
                "status_code": r.status_code,
                "probe_error": r.probe_error.value if r.probe_error else None,
            }
            for r in filtered_results
        ]

        # Create summary
        total = len(results)
        success = sum(1 for r in results if r.probe_error is None)
        failed = total - success
        summary = f"Probed {total} URLs: {success} successful, {failed} failed"

        return json.dumps(
            {
                "results": response_results,
                "summary": summary,
            }
        )

    except Exception as e:
        logger.error("Unhandled exception in search_certificates", exc_info=True)
        return json.dumps(
            {
                "error": str(e),
                "results": [],
                "summary": "",
            }
        )


def _list_certificates(
    domain: str,
    provider: str = "certkit.io",
    clean: bool = True,
    strip: bool = False,
) -> str:
    """List certificate URLs without probing."""
    logger.info(f"Listing certificates for domain={domain} with provider={provider}")

    # Validate parameters
    try:
        domain = strip_url(domain)
    except ValueError as e:
        return _error_response(str(e), is_search=False)
    error = _validate_params(domain, provider, is_search=False)
    if error:
        return error

    try:
        provider_cls = PROVIDERS[provider]()
    except Exception as e:
        logger.error(f"Failed to initialize provider {provider}: {e}", exc_info=True)
        return json.dumps(
            {
                "error": f"Failed to initialize provider {provider}: {e}",
                "urls": [],
            }
        )

    try:
        options = Options(timeout=0, clean=clean)

        # Fetch URLs from the provider
        urls = provider_cls.fetch_urls(domain, options)

        if strip:
            urls = sorted({url.split("://", 1)[-1] for url in urls})

        return json.dumps(
            {
                "urls": urls,
            }
        )

    except Exception as e:
        logger.error("Unhandled exception in list_certificates", exc_info=True)
        return json.dumps(
            {
                "error": str(e),
                "urls": [],
            }
        )


async def handle_call_tool(
    server: MCPServer, name: str, arguments: dict[str, Any]
) -> str:
    """Handle tool calls from the MCP client."""
    if name == "search_certificates":
        # Sync work (blocking HTTP + asyncio.run) must not run on the server's loop.
        return await anyio.to_thread.run_sync(
            partial(
                _search_certificates,
                domain=arguments.get("domain", ""),
                provider=arguments.get("provider", "certkit.io"),
                timeout=arguments.get("timeout", 2),
                batch_size=arguments.get("batch_size", 10),
                filter_status=arguments.get("filter_status"),
                filter_error=arguments.get("filter_error"),
                clean=arguments.get("clean", True),
            )
        )
    elif name == "list_certificates":
        return await anyio.to_thread.run_sync(
            partial(
                _list_certificates,
                domain=arguments.get("domain", ""),
                provider=arguments.get("provider", "certkit.io"),
                clean=arguments.get("clean", True),
                strip=arguments.get("strip", False),
            )
        )
    else:
        return json.dumps({"error": f"Unknown tool: {name}"})


def create_server() -> MCPServer:
    """Create and configure the MCP server."""
    server = MCPServer("cert-host-scraper")

    @server.tool()
    async def search_certificates(domain: str, provider: str = "certkit.io") -> str:
        """Search for certificates for a domain."""
        return await handle_call_tool(
            server, "search_certificates", {"domain": domain, "provider": provider}
        )

    @server.tool()
    async def list_certificates(domain: str, provider: str = "certkit.io") -> str:
        """List certificates for a domain."""
        return await handle_call_tool(
            server, "list_certificates", {"domain": domain, "provider": provider}
        )

    return server
