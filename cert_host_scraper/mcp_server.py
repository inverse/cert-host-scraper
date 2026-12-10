"""MCP server for cert-host-scraper."""

from __future__ import annotations

import json
import logging
from typing import Any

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
                },
                "batch_size": {
                    "type": "integer",
                    "description": "Number of concurrent requests",
                    "default": 10,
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
                    "description": "Remove query parameters from URLs",
                    "default": False,
                },
                "strip": {
                    "type": "boolean",
                    "description": "Strip protocol from URLs",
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
) -> str:
    """Search certificates and probe URLs."""
    try:
        if provider not in PROVIDERS:
            return json.dumps(
                {
                    "error": f"Unknown provider: {provider}. Must be one of: crt.sh, certkit.io",
                    "results": [],
                    "summary": "",
                }
            )

        provider_cls = PROVIDERS[provider]()
        options = Options(timeout=timeout, clean=False)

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
        logger.exception("Error in search_certificates")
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
    clean: bool = False,
    strip: bool = False,
) -> str:
    """List certificate URLs without probing."""
    try:
        if provider not in PROVIDERS:
            return json.dumps(
                {
                    "error": f"Unknown provider: {provider}. Must be one of: crt.sh, certkit.io",
                    "urls": [],
                }
            )

        provider_cls = PROVIDERS[provider]()
        options = Options(timeout=0, clean=clean)

        # Fetch URLs from the provider
        urls = provider_cls.fetch_urls(domain, options)

        # Strip protocol if requested
        if strip:
            urls = [strip_url(url) for url in urls]

        return json.dumps(
            {
                "urls": urls,
            }
        )

    except Exception as e:
        logger.exception("Error in list_certificates")
        return json.dumps(
            {
                "error": str(e),
                "urls": [],
            }
        )


async def handle_call_tool(server: Server, name: str, arguments: dict[str, Any]) -> str:
    """Handle tool calls from the MCP client."""
    if name == "search_certificates":
        return _search_certificates(
            domain=arguments.get("domain", ""),
            provider=arguments.get("provider", "certkit.io"),
            timeout=arguments.get("timeout", 2),
            batch_size=arguments.get("batch_size", 10),
            filter_status=arguments.get("filter_status"),
            filter_error=arguments.get("filter_error"),
        )
    elif name == "list_certificates":
        return _list_certificates(
            domain=arguments.get("domain", ""),
            provider=arguments.get("provider", "certkit.io"),
            clean=arguments.get("clean", False),
            strip=arguments.get("strip", False),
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
