"""Review links must never become citation evidence."""

import argparse
import asyncio
from contextlib import nullcontext
from copy import deepcopy
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from refchecker.core.report_builder import ReportBuilder
from refchecker.core.source_suggestions import (
    add_source_option,
    add_source_suggestions,
)


def hit(url, title="A missing paper"):
    return SimpleNamespace(title=title, url=url, description="Related results")


@pytest.fixture
def router(monkeypatch):
    client = Mock()
    factory = Mock(return_value=nullcontext(client))
    monkeypatch.setitem(
        sys.modules, "web_router", SimpleNamespace(WebRouter=factory)
    )
    monkeypatch.setenv("NIMBLE_API_KEY", "must-be-ignored")
    return client, factory


@pytest.fixture
def entry():
    return {
        "error_type": "unverified",
        "ref_title": "A missing paper",
        "original_reference": {
            "title": "A missing paper",
            "authors": ["A. One", "B. Two"],
            "year": 2026,
            "venue": "Example Conference",
            "raw_text": "private notes",
            "citation_contexts": ["manuscript text"],
        },
        "source_url": "file:///unpublished.pdf",
        "hallucination_assessment": {"verdict": "UNCERTAIN", "link": None},
    }


def test_search_is_opt_in(entry, router):
    parser = argparse.ArgumentParser()
    add_source_option(parser)
    assert not parser.parse_args([]).webrouter_sources
    assert parser.parse_args(["--webrouter-sources"]).webrouter_sources
    _, factory = router
    add_source_suggestions(
        [
            {**entry, "error_type": "year"},
            {**entry, "status": "verified"},
            {**entry, "authoritative_urls": [{"url": "https://example.org"}]},
            {**entry, "ref_url_cited": "https://example.org"},
            {**entry, "hallucination_assessment": {"verdict": "LIKELY"}},
            {
                **entry,
                "hallucination_assessment": {
                    "web_search": {"academic_urls": ["https://example.org"]}
                },
            },
            {"status": "unverified", "title": " "},
            None,
        ]
    )
    factory.assert_not_called()


def test_cli_and_web_link_candidates_preserve_verdict(entry, router, tmp_path):
    client, factory = router
    client.search.return_value = SimpleNamespace(
        provider="nimble",
        results=[
            hit("javascript:alert(1)"),
            hit("https://[bad"),
            hit("https://example.org/\n"),
            hit("https://someone@example.org/"),
            hit("https://aclanthology.org/N19-1423/"),
            hit("https://aclanthology.org/N19-1423.pdf"),
            hit("https://example.org/2"),
            hit("https://example.org/3"),
            hit("https://example.org/4"),
        ],
    )
    before = deepcopy(entry)
    web = {
        "status": "unverified",
        "original_reference": entry["original_reference"],
    }
    add_source_suggestions([entry, web])
    factory.assert_called_once_with(use_environment=False)
    client.search.assert_called_once_with(
        "Title: A missing paper\nAuthors: A. One, B. Two\n"
        "Year: 2026\nVenue: Example Conference",
        max_results=5,
        timeout=10,
        data_apis=False,
    )
    links = entry["source_suggestions"]
    assert web["source_suggestions"] == links
    assert web["status"] == "unverified"
    assert entry == {**before, "source_suggestions": links}
    assert [item["url"] for item in links] == [
        "https://aclanthology.org/N19-1423/",
        "https://example.org/2",
        "https://example.org/3",
    ]
    assert links[0]["provider"] == "nimble"
    assert links[0]["snippet"] == "Related results"
    payload = {"records": [entry], "papers": [], "summary": {}}
    for fmt in ("json", "jsonl", "csv", "text"):
        path = tmp_path / fmt
        ReportBuilder(str(path), fmt).write_structured_report(payload)
        assert links[0]["url"] in path.read_text()
    assert json.loads((tmp_path / "json").read_text())["records"][0] == entry
    assert (
        "Title matches only. Check each source before citing it."
        in (tmp_path / "text").read_text()
    )


def test_rejects_unrelated_and_missing_titles(router):
    client, _ = router
    entry = {
        "status": "unverified",
        "title": "A Completely Made Up Paper On Quantum Giraffes",
    }
    client.search.return_value = SimpleNamespace(
        provider="nimble",
        results=[
            hit("https://example.org/1", "The evolution of giraffes"),
            hit("https://example.org/2", "Quantum Physics - arXiv"),
            hit("https://example.org/3", None),
        ],
    )
    add_source_suggestions([entry])
    client.search.assert_called_once()
    assert "source_suggestions" not in entry


def test_filter_before_deduplication_and_limit(router):
    client, _ = router
    entry = {"status": "unverified", "title": "A missing paper"}
    url = "https://example.org/paper"
    client.search.return_value = SimpleNamespace(
        provider="nimble",
        results=[
            hit(url, "Index of publications"),
            hit("https://example.org/2", "Citations"),
            hit("https://example.org/3", "Search results"),
            hit(url, "A Missing Paper, 2026"),
        ],
    )
    add_source_suggestions([entry])
    assert [item["url"] for item in entry["source_suggestions"]] == [url]


def test_budget_limits_slow_searches_and_preserves_results(
    router, monkeypatch
):
    client, _ = router
    clock = Mock(return_value=0.0)
    monkeypatch.setattr("refchecker.core.source_suggestions.monotonic", clock)
    records = [
        {"status": "unverified", "title": f"Study {i}"} for i in range(100)
    ]

    def slow_search(query, *, timeout, **kwargs):
        clock.return_value += timeout
        if clock.return_value > 10:
            raise TimeoutError
        return SimpleNamespace(
            provider="nimble",
            results=[hit("https://example.org/1", "Study 0")],
        )

    client.search.side_effect = slow_search
    add_source_suggestions(records)
    assert [c.kwargs["timeout"] for c in client.search.call_args_list] == [
        10,
        5,
    ]
    assert records[0]["source_suggestions"]
    assert all("source_suggestions" not in r for r in records[1:])


@pytest.mark.parametrize("failure", [False, True])
def test_failed_or_empty_search_preserves_original(entry, router, failure):
    client, _ = router
    before = deepcopy(entry)
    if failure:
        client.search.side_effect = TimeoutError()
    else:
        client.search.return_value = SimpleNamespace(results=[])
    add_source_suggestions([entry])
    assert entry == before


def test_extra_missing(entry, monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "web_router", None)
    before = deepcopy(entry)
    add_source_suggestions([entry])
    assert entry == before
    assert "academic-refchecker[webrouter]" in caplog.text


def test_source_links_stay_out_of_shared_cache(tmp_path, monkeypatch):
    monkeypatch.setenv('REFCHECKER_DATA_DIR', str(tmp_path))
    from backend.database import Database

    async def run():
        db = Database(str(tmp_path / "checks.db"))
        await db.init_db()
        ref = {
            "title": "A missing paper",
            "authors": ["A. One"],
            "year": 2026,
            "status": "unverified",
            "source_suggestions": [{"url": "https://example.org/paper"}],
        }
        await db.upsert_verified_reference(ref)
        cached = await db.lookup_verified_reference(ref)
        assert "source_suggestions" not in cached["result"]
        assert ref["source_suggestions"]

    asyncio.run(run())
