"""Paper search and open-access download. No network: every answer is a canned body."""

from __future__ import annotations

import io
import json
import urllib.error
from collections.abc import Mapping
from typing import Any

import pytest

from mimem import literature as lit

CONFIG = lit.SearchConfig()


def openalex_body(**work: Any) -> bytes:
    base: dict[str, Any] = {
        "id": "https://openalex.org/W1",
        "doi": "https://doi.org/10.1000/ABC",
        "display_name": "Dendrites in  lithium anodes",
        "publication_year": 2020,
        "authorships": [{"author": {"display_name": "A. Author"}}],
        "cited_by_count": 12,
        "abstract_inverted_index": {"Lithium": [0], "grows": [1], "dendrites": [2]},
        "best_oa_location": {"pdf_url": "https://repo.example.org/a.pdf"},
        "primary_location": {
            "landing_page_url": "https://publisher.example.com/a",
            "source": {"display_name": "J. Batteries"},
        },
    }
    base.update(work)
    return json.dumps({"results": [base]}).encode()


def s2_body(**item: Any) -> bytes:
    base: dict[str, Any] = {
        "title": "Dendrites in lithium anodes",
        "authors": [{"name": "A. Author"}],
        "year": 2020,
        "abstract": "Lithium grows dendrites, which short the cell.",
        "citationCount": 30,
        "externalIds": {"DOI": "10.1000/abc"},
        "openAccessPdf": {"url": ""},
        "url": "https://www.semanticscholar.org/paper/1",
        "venue": "",
    }
    base.update(item)
    return json.dumps({"data": [base]}).encode()


ARXIV_BODY = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2001.00001v1</id>
    <title>A preprint
      on plating</title>
    <published>2019-12-31T00:00:00Z</published>
    <summary>Plating is uneven.</summary>
    <author><name>B. Writer</name></author>
    <link href="https://arxiv.org/abs/2001.00001v1" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/2001.00001v1" rel="related" type="application/pdf" title="pdf"/>
  </entry>
</feed>"""


class Canned:
    """A fetch that answers by host and records what it was asked."""

    def __init__(self, answers: Mapping[str, bytes | Exception]) -> None:
        self.answers = answers
        self.asked: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: Mapping[str, str]) -> bytes:
        self.asked.append((url, dict(headers)))
        for host, answer in self.answers.items():
            if host in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise AssertionError(f"unexpected request to {url}")


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "Nope", {}, io.BytesIO())  # type: ignore[arg-type]


def test_openalex_results_are_read_and_the_abstract_put_back_in_order() -> None:
    fetch = Canned({"openalex": openalex_body()})
    (paper,) = lit.search_openalex("dendrites", CONFIG, fetch, 5)
    assert paper.title == "Dendrites in lithium anodes"
    assert paper.abstract == "Lithium grows dendrites"
    assert paper.doi == "10.1000/abc"
    assert paper.link == "https://doi.org/10.1000/abc"
    assert paper.pdf_url == "https://repo.example.org/a.pdf"
    assert paper.venue == "J. Batteries"
    assert "mailto" not in fetch.asked[0][0], "no email unless one is set"


def test_the_contact_email_and_keys_are_sent_only_when_set() -> None:
    config = lit.SearchConfig(
        contact_email="me@example.org", openalex_key="ok", semantic_scholar_key="sk"
    )
    fetch = Canned({"openalex": openalex_body(), "semanticscholar": s2_body()})
    lit.search_openalex("x", config, fetch, 5)
    lit.search_semantic_scholar("x", config, fetch, 5)
    assert "mailto=me%40example.org" in fetch.asked[0][0]
    assert "api_key=ok" in fetch.asked[0][0]
    assert fetch.asked[1][1] == {"x-api-key": "sk"}


def test_config_reads_the_environment() -> None:
    config = lit.SearchConfig.from_env({"MIMEM_CONTACT_EMAIL": "me@example.org"})
    assert config.can_ask_unpaywall
    assert not lit.SearchConfig.from_env({}).can_ask_unpaywall


def test_semantic_scholar_without_a_link_has_no_pdf() -> None:
    (paper,) = lit.search_semantic_scholar("x", CONFIG, Canned({"semantic": s2_body()}), 5)
    assert paper.pdf_url is None
    assert paper.citations == 30


def test_arxiv_entries_always_carry_their_pdf_and_no_citation_count() -> None:
    fetch = Canned({"arxiv": ARXIV_BODY})
    (paper,) = lit.search_arxiv("lithium plating", CONFIG, fetch, 5)
    assert paper.title == "A preprint on plating"
    assert paper.year == 2019
    assert paper.pdf_url == "https://arxiv.org/pdf/2001.00001v1"
    assert paper.citations is None
    assert "all%3Alithium+AND+all%3Aplating" in fetch.asked[0][0]


def test_the_same_paper_from_two_indexes_is_merged_keeping_the_best_of_each() -> None:
    fetch = Canned({"openalex": openalex_body(), "semantic": s2_body()})
    result = lit.search(
        "dendrites", (lit.OPENALEX, lit.SEMANTIC_SCHOLAR), config=CONFIG, fetch=fetch
    )
    (paper,) = result.papers
    assert paper.citations == 30
    assert paper.abstract.startswith("Lithium grows dendrites, which")
    assert paper.pdf_url == "https://repo.example.org/a.pdf"
    assert paper.found_in == (lit.OPENALEX, lit.SEMANTIC_SCHOLAR)


def test_one_title_with_two_dois_stays_two_papers() -> None:
    a = lit.Paper(title="Editorial", doi="10.1/a")
    b = lit.Paper(title="Editorial", doi="10.1/b")
    assert lit.merge([a, b]) == [a, b]


def test_a_preprint_without_a_doi_merges_with_its_published_version_by_title() -> None:
    published = lit.Paper(title="Dendrites: a review", doi="10.1/x", citations=5)
    preprint = lit.Paper(title="Dendrites - A Review", pdf_url="https://arxiv.org/pdf/1")
    (merged,) = lit.merge([published, preprint])
    assert merged.pdf_url == "https://arxiv.org/pdf/1" and merged.doi == "10.1/x"


def test_an_index_that_fails_is_reported_and_the_others_still_answer() -> None:
    fetch = Canned({"openalex": http_error(429), "arxiv": ARXIV_BODY})
    result = lit.search("x", (lit.OPENALEX, lit.ARXIV), config=CONFIG, fetch=fetch)
    assert [p.title for p in result.papers] == ["A preprint on plating"]
    assert "too many requests" in result.failures[lit.OPENALEX]


def test_a_refusal_points_at_what_was_sent_with_the_search() -> None:
    fetch = Canned({"openalex": http_error(403)})
    mine = lit.SearchConfig(contact_email="me@example.org")
    result = lit.search("x", (lit.OPENALEX,), config=mine, fetch=fetch)
    assert "HTTP 403" in result.failures[lit.OPENALEX]
    assert "contact email: check Settings" in result.failures[lit.OPENALEX]
    assert "key" not in result.failures[lit.OPENALEX]


def test_a_refusal_with_nothing_saved_does_not_blame_settings() -> None:
    fetch = Canned({"openalex": http_error(403)})
    result = lit.search("x", (lit.OPENALEX,), config=lit.SearchConfig(), fetch=fetch)
    assert "Settings" not in result.failures[lit.OPENALEX]


def test_an_html_page_instead_of_json_is_a_failure_not_a_crash() -> None:
    result = lit.search("x", (lit.OPENALEX,), config=CONFIG, fetch=Canned({"openalex": b"<html>"}))
    assert result.failures[lit.OPENALEX] == "the answer was not JSON"


def test_an_empty_query_asks_nobody() -> None:
    assert lit.search("  ", config=CONFIG, fetch=Canned({})).papers == []


def test_a_link_that_is_not_http_is_dropped() -> None:
    body = openalex_body(best_oa_location={"pdf_url": "javascript:alert(1)"})
    (paper,) = lit.search_openalex("x", CONFIG, Canned({"openalex": body}), 5)
    assert paper.pdf_url is None


def test_unpaywall_needs_an_email() -> None:
    with pytest.raises(lit.LiteratureError, match="MIMEM_CONTACT_EMAIL"):
        lit.unpaywall_pdf("10.1/x", CONFIG, Canned({}))


def test_unpaywall_gives_the_free_pdf_or_none() -> None:
    config = lit.SearchConfig(contact_email="me@example.org")
    found = json.dumps({"best_oa_location": {"url_for_pdf": "https://repo.example.org/b.pdf"}})
    assert (
        lit.unpaywall_pdf("10.1/x", config, Canned({"unpaywall": found.encode()}))
        == "https://repo.example.org/b.pdf"
    )
    closed = json.dumps({"best_oa_location": None}).encode()
    assert lit.unpaywall_pdf("10.1/x", config, Canned({"unpaywall": closed})) is None
    assert lit.unpaywall_pdf("10.1/x", config, Canned({"unpaywall": http_error(404)})) is None


def test_a_pdf_is_downloaded() -> None:
    data = lit.download_pdf("https://repo.example.org/a.pdf", Canned({"repo": b"%PDF-1.7 ..."}))
    assert data.startswith(b"%PDF-")


def test_a_landing_page_is_refused_not_guessed_at() -> None:
    with pytest.raises(lit.LiteratureError, match="web page, not a PDF"):
        lit.download_pdf("https://repo.example.org/a.pdf", Canned({"repo": b"<html>login</html>"}))


def test_a_pdf_over_the_cap_is_refused() -> None:
    with pytest.raises(lit.LiteratureError, match="larger than"):
        lit.download_pdf("https://r.org/a.pdf", Canned({"r.org": b"%PDF-" + b"0" * 2048}), 1024)


def test_only_web_addresses_are_fetched() -> None:
    with pytest.raises(lit.LiteratureError, match="not a web address"):
        lit.download_pdf("file:///etc/passwd", Canned({}))


def test_the_filename_comes_from_the_title() -> None:
    assert lit.pdf_filename(lit.Paper(title="Li/Na: a review?")) == "Li-Na-a-review.pdf"
    assert lit.pdf_filename(lit.Paper(title="???")) == "paper.pdf"
