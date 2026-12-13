from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from importlib.metadata import version

__version__ = version("cert-host-scraper")

import anyio
import click
from mcp.server.stdio import stdio_server
from requests import RequestException
from rich import box
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.table import Table

from cert_host_scraper.mcp_server import create_server
from cert_host_scraper.prober_error import ProbeStatus
from cert_host_scraper.providers import CertKit, CrtSh, Provider
from cert_host_scraper.scraper import (
    Options,
    Result,
    UrlResult,
    process_urls,
)
from cert_host_scraper.utils import strip_url

NO_STATUS_CODE_FILTER = 0
NO_STATUS_CODE_TIMEOUT = -1
NO_STATUS_CODE_DISPLAY = "-"

PROBE_REASONS = {
    ProbeStatus.DNS_ERROR: "DNS lookup failed",
    ProbeStatus.TLS_ERROR: "TLS handshake failed",
    ProbeStatus.CONNECTION_REFUSED: "connection refused",
    ProbeStatus.TIMEOUT: "timed out",
    ProbeStatus.OTHER: "request failed",
}


def _render_json_output(results: list[UrlResult]) -> str:
    return json.dumps(
        [
            {
                "url": r.url,
                "status_code": r.status_code,
                "probe_error": r.probe_error.value if r.probe_error else None,
            }
            for r in results
        ],
        indent=2,
    )


def _result_rank(r: UrlResult) -> tuple[int, str]:
    if r.probe_error is not None:
        group = 0
    elif 200 <= r.status_code < 300:
        group = 1
    elif 300 <= r.status_code < 400:
        group = 2
    else:
        group = 3
    return (group, r.url)


def _status_cell(r: UrlResult) -> str:
    if r.probe_error is not None or r.status_code == NO_STATUS_CODE_TIMEOUT:
        return f"[red]{NO_STATUS_CODE_DISPLAY}[/red]"
    if 200 <= r.status_code < 400:
        return f"[green]{r.status_code}[/green]"
    return f"[red]{r.status_code}[/red]"


def _reason_cell(r: UrlResult) -> str:
    if r.probe_error is None:
        return ""
    return f"[red]{PROBE_REASONS[r.probe_error]}[/red]"


def _summary(results: list[UrlResult]) -> str:
    failed = sum(1 for r in results if r.probe_error is not None)
    ok = sum(1 for r in results if r.probe_error is None and 200 <= r.status_code < 300)
    redirected = sum(
        1 for r in results if r.probe_error is None and 300 <= r.status_code < 400
    )
    errored = len(results) - failed - ok - redirected

    parts = [f"{len(results)} checked", f"[green]{ok} ok[/green]"]
    if redirected:
        parts.append(f"{redirected} redirect")
    if errored:
        parts.append(f"[red]{errored} error[/red]")
    if failed:
        parts.append(f"[red]{failed} failed[/red]")
    return "  ".join(parts)


def _render_table_output(results: list[UrlResult], console: Console) -> None:
    table = Table(box=box.ROUNDED, header_style="bold")
    table.add_column("URL", overflow="ellipsis")
    table.add_column("Status", justify="right")
    table.add_column("Reason")
    for r in sorted(results, key=_result_rank):
        table.add_row(r.url, _status_cell(r), _reason_cell(r))
    console.print(table)
    if results:
        console.print(_summary(results), highlight=False)


def validate_result(_ctx: click.core.Context, _param: click.core.Option, value: str):
    if value is None:
        return NO_STATUS_CODE_FILTER

    status = value.strip().lower()
    try:
        return ProbeStatus(status)
    except ValueError:
        pass

    try:
        status_code = int(status)
    except ValueError as e:
        raise click.BadParameter(
            "must be an HTTP status code or one of: "
            + ", ".join(p.value for p in ProbeStatus)
        ) from e

    if not (100 <= status_code <= 599):
        raise click.BadParameter("status code must be between 100 and 599")

    return status_code


class Output:
    TABLE = "table"
    JSON = "json"

    @classmethod
    def values(cls) -> list:
        return [cls.TABLE, cls.JSON]


RENDERERS = {
    Output.TABLE: lambda results: _render_table_output(results, Console()),
    Output.JSON: lambda results: click.echo(_render_json_output(results)),
}

PROVIDERS = {
    "crt.sh": CrtSh,
    "certkit.io": CertKit,
}


def _fetch_urls_with_spinner(
    provider: Provider, search: str, options: Options
) -> list[str]:
    # stderr keeps stdout clean for piping.
    with Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        console=Console(stderr=True),
        transient=True,
    ) as progress:
        progress.add_task(f"Searching for {search}", total=None)
        return provider.fetch_urls(search, options)


def _fetch(
    search: str, provider: str, options: Options, show_progress: bool
) -> list[str]:
    source = PROVIDERS[provider]()
    fetch = _fetch_urls_with_spinner if show_progress else Provider.fetch_urls
    try:
        return fetch(source, search, options)
    except RequestException as e:
        click.echo(f"Failed to search for results: {e}")
        sys.exit(1)


def _source_options(f: Callable) -> Callable:
    """Arguments shared by every command that queries a CT log."""
    f = click.option(
        "--provider",
        type=click.Choice(sorted(PROVIDERS)),
        required=False,
        default="certkit.io",
        help="Certificate transparency source to search",
    )(f)
    f = click.option(
        "--strip/--no-strip",
        is_flag=True,
        help="Remove protocol and leading www from search",
        default=True,
    )(f)
    f = click.option(
        "--clean/--no-clean", is_flag=True, help="Clean wildcard results", default=True
    )(f)
    return click.argument("search")(f)


@click.group()
@click.option("--debug", is_flag=True, help="Whether to enable debug level output")
@click.version_option(__version__, message="%(version)s")
def cli(debug: bool):
    log_level = logging.DEBUG if debug else logging.INFO
    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    # Add a handler if none exists (basicConfig is a no-op if handlers already exist)
    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(log_level)
        formatter = logging.Formatter("%(levelname)s:%(name)s:%(message)s")
        handler.setFormatter(formatter)
        root_logger.addHandler(handler)


@cli.command()
@_source_options
@click.option(
    "--result",
    help="HTTP status code or failure class (dns, tls, refused, timeout, other) to filter on",
    callback=validate_result,
)
@click.option("--timeout", help="Seconds before timing out on each request", default=2)
@click.option(
    "--batch-size",
    help="Number of URLs to process at once",
    default=20,
)
@click.option(
    "--output", type=click.Choice(Output.values()), required=False, default="table"
)
def search(
    search: str,
    clean: bool,
    strip: bool,
    provider: str,
    result: int | ProbeStatus,
    timeout: int,
    batch_size: int,
    output: str,
):
    """
    Search the certificate transparency log and probe each URL.
    """
    if strip:
        search = strip_url(search)

    render = RENDERERS[output]
    show_progress = output == Output.TABLE

    options = Options(timeout, clean)
    urls = _fetch(search, provider, options, show_progress)

    if show_progress:
        click.echo(f"Using {provider} results for {search}")
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TextColumn("({task.completed}/{task.total})"),
            transient=True,
        ) as progress:
            task_id = progress.add_task("Checking URLs", total=len(urls))
            scraped_results = process_urls(
                urls,
                options,
                batch_size,
                on_progress=lambda: progress.advance(task_id),
            )
    else:
        scraped_results = process_urls(urls, options, batch_size)

    results = Result(scraped_results)
    if result != NO_STATUS_CODE_FILTER:
        display = results.filter_by_status(result)
    else:
        display = results.scraped

    render(display)


@cli.command("list")
@_source_options
@click.option(
    "--output", type=click.Choice(["text", "json"]), required=False, default="text"
)
def list_urls(search: str, clean: bool, strip: bool, provider: str, output: str):
    """
    List URLs from the certificate transparency log without probing them.
    """
    if strip:
        search = strip_url(search)

    # Providers only read `clean`; the probe timeout is unused here.
    options = Options(timeout=0, clean=clean)
    urls = sorted(_fetch(search, provider, options, show_progress=output == "text"))

    if output == "json":
        click.echo(json.dumps(urls, indent=2))
    else:
        for url in urls:
            click.echo(url)


@cli.command()
@click.option("--stdio", is_flag=True, help="Use stdio transport for MCP server")
def mcp(stdio: bool):
    """Run the MCP (Model Context Protocol) server."""
    if not stdio:
        click.echo("Error: --stdio flag is required", err=True)
        sys.exit(1)

    async def serve():
        server = create_server()
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream, write_stream, server.create_initialization_options()
            )

    anyio.run(serve)


if __name__ == "__main__":  # pragma: no cover
    cli()
