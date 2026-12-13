"""MCP server for cert-host-scraper."""

from __future__ import annotations

import json
import logging
from functools import partial
from typing import Any

import anyio
from mcp.server import Server
from mcp.types import TextContent, Tool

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
            f"Unknown provider: {provider}. Must be one of: crt.sh, certkit.io",
            is_search,
        )

    return None


def _build_search_certificates_tool() -> Tool:
    """Define the search_certificates tool."""
    return Tool(
        name="search_certificates",
        description="Search certificate transparency logs for a domain, probe each URL found, and return structured results",
        inputSchema={
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "The domain to search for",
                },
                "provider": {
                    "type": "string",
                    "enum": ["crt.sh", "certkit.io"],
                    "description": "The certificate transparency log provider",
                    "default": "certkit.io",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Timeout in seconds for each probe request",
                    "default": 2,
                    "minimum": 1,
                },
                "batch_size": {
                    "type": "integer",
                    "description": "Number of concurrent requests",
                    "default": 10,
                    "minimum": 1,
                },
                "filter_status": {
                    "type": "integer",
                    "description": "Optional HTTP status code to filter results (e.g., 200, 403)",
                },
                "filter_error": {
                    "type": "string",
                    "enum": ["dns", "tls", "refused", "timeout", "other"],
                    "description": "Optional probe error type to filter results",
                },
                "clean": {
                    "type": "boolean",
                    "description": "Skip wildcard entries (e.g. *.example.com), which cannot be probed",
                    "default": True,
                },
            },
            "required": ["domain"],
        },
    )


def _build_list_certificates_tool() -> Tool:
    """Define the list_certificates tool."""
    return Tool(
        name="list_certificates",
        description="List URLs from certificate transparency logs for a domain without probing",
        inputSchema={
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "The domain to search for",
                },
                "provider": {
                    "type": "string",
                    "enum": ["crt.sh", "certkit.io"],
                    "description": "The certificate transparency log provider",
                    "default": "certkit.io",
                },
                "clean": {
                    "type": "boolean",
                    "description": "Skip wildcard entries (e.g. *.example.com)",
                    "default": True,
                },
                "strip": {
                    "type": "boolean",
                    "description": "Return bare hostnames (no https:// scheme), deduplicated and sorted",
                    "default": False,
                },
            },
            "required": ["domain"],
        },
    )


def _search_certificates(
    domain: str,
    provider: str,
    timeout: int = 2,
    batch_size: int = 10,
    filter_status: int | None = None,
    filter_error: str | None = None,
    clean: bool = True,
) -> str:
    """Search certificates and probe URLs."""
    logger.info(f"Searching certificates for domain={domain} with provider={provider}")

    # Validate parameters
    domain = strip_url(domain)
    error = _validate_params(domain, provider, is_search=True)
    if error:
        return error
    if timeout < 1 or batch_size < 1:
        return _error_response("timeout and batch_size must be at least 1")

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
    provider: str,
    clean: bool = True,
    strip: bool = False,
) -> str:
    """List certificate URLs without probing."""
    logger.info(f"Listing certificates for domain={domain} with provider={provider}")

    # Validate parameters
    domain = strip_url(domain)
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


async def handle_call_tool(server: Server, name: str, arguments: dict[str, Any]) -> str:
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


def create_server() -> Server:
    """Create and configure the MCP server."""
    server = Server("cert-host-scraper")

    # Register tools
    @server.list_tools()
    async def list_tools():
        return [
            _build_search_certificates_tool(),
            _build_list_certificates_tool(),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]):
        result = await handle_call_tool(server, name, arguments)
        return [TextContent(type="text", text=result)]

    return server
