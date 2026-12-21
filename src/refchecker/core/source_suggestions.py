"""Optional links for manual review after verification."""

import logging
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)


def add_source_option(parser):
    parser.add_argument(
        "--webrouter-sources",
        action="store_true",
        help="Search unresolved references via WebRouter. Sends title, "
        "authors, year and venue to providers including Nimble.",
    )


def _query(record):
    # CLI/bulk reports use error_type. The web wrapper has a settled status.
    if record.get("status", record.get("error_type")) != "unverified":
        return None
    assessment = record.get("hallucination_assessment") or {}
    ref = record.get("original_reference") or record
    if (
        record.get("authoritative_urls")
        or record.get("ref_verified_url")
        or record.get("ref_url_cited")
        or record.get("cited_url")
        or ref.get("url")
        or ref.get("cited_url")
        or assessment.get("link")
        or (assessment.get("web_search") or {}).get("academic_urls")
        or assessment.get("verdict") in ("LIKELY", "UNLIKELY")
    ):
        return None

    # Only send citation fields, never the surrounding manuscript.
    title = ref.get("title") or record.get("ref_title")
    if not isinstance(title, str) or not title.strip():
        return None
    authors = ref.get("authors") or record.get("ref_authors_cited")
    if isinstance(authors, list):
        authors = ", ".join(a for a in authors if isinstance(a, str))
    fields = [
        ("Title", title),
        ("Authors", authors),
        ("Year", ref.get("year") or record.get("ref_year_cited")),
        (
            "Venue",
            ref.get("venue")
            or ref.get("journal")
            or record.get("ref_venue_cited"),
        ),
    ]
    return "\n".join(
        f"{name}: {value}"
        for name, value in fields
        if isinstance(value, (str, int)) and value
    )


def _plain(value):
    # Do not let provider text inject terminal escapes into reports.
    return "".join(
        c for c in " ".join((value or "").split()) if c.isprintable()
    )


def _links(response):
    links, seen = [], set()
    for hit in response.results:
        url = hit.url or ""
        if (
            not isinstance(url, str)
            or not url.isprintable()
            or "\\" in url
            or any(c.isspace() for c in url)
        ):
            continue
        try:
            parts = urlsplit(url)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or parts.username is not None
            ):
                continue
            key = (
                parts.hostname,
                parts.port,
                parts.path.rstrip("/").removesuffix(".pdf"),
                parts.query,
            )
        except ValueError:
            continue
        if key in seen:
            continue
        seen.add(key)
        links.append(
            {
                "title": _plain(hit.title) or parts.hostname,
                "url": url,
                "snippet": _plain(hit.description)[:300],
                "provider": response.provider,
            }
        )
        if len(links) == 3:
            break
    return links


def add_source_suggestions(records, *, cancelled=None):
    """Attach links with one request per distinct citation query."""
    queries = {}
    for record in records:
        if record and (query := _query(record)):
            queries.setdefault(query, []).append(record)
    if not queries:
        return
    try:
        from web_router import WebRouter  # type: ignore[import-not-found]
    except ImportError:
        logger.warning(
            "Install academic-refchecker[webrouter] for source search."
        )
        return

    try:
        with WebRouter(use_environment=False) as router:
            for query, matches in queries.items():
                if cancelled and cancelled():
                    break
                try:
                    links = _links(
                        router.search(
                            query, max_results=5, timeout=10, data_apis=False
                        )
                    )
                except Exception:
                    # Keep the completed report if a provider fails.
                    logger.warning(
                        "WebRouter lookup failed. Keeping original result."
                    )
                    continue
                if links:
                    for record in matches:
                        record["source_suggestions"] = links
    except Exception:
        logger.warning("WebRouter unavailable. Keeping original results.")


def source_lines(record):
    links = (record or {}).get("source_suggestions")
    if links:
        title = record.get("ref_title") or record.get("title") or ""
        yield f"Possible sources to review for {_plain(title)}"
        for hit in links:
            yield f"  - {hit['title']} ({hit['provider']}) {hit['url']}"
