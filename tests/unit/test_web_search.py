"""The paper search page. No network: the HTTP call is a stand-in that answers from a table."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from web_support import PAPER, client

from mimem.web.keys import CONTACT_EMAIL

OPEN = {
    "display_name": "An open paper",
    "doi": "10.1/open",
    "best_oa_location": {"pdf_url": "https://repo.example.org/open.pdf"},
    "cited_by_count": 7,
}
CLOSED = {
    "display_name": "A paywalled paper",
    "doi": "10.1/closed",
    "best_oa_location": None,
    "primary_location": {"landing_page_url": "https://publisher.example.com/closed"},
}


def fake_fetch(answers: Mapping[str, bytes]):  # type: ignore[no-untyped-def]
    asked: list[str] = []

    def fetch(url: str, headers: Mapping[str, str]) -> bytes:
        asked.append(url)
        for host, body in answers.items():
            if host in url:
                return body
        raise OSError(f"no route to {url}")

    fetch.asked = asked  # type: ignore[attr-defined]
    return fetch


def openalex(*works: dict[str, object]) -> bytes:
    return json.dumps({"results": list(works)}).encode()


def token_for(page: str, title: str) -> str:
    block = page[page.index(title) :]
    found = re.search(r'name="token" value="([^"]+)"', block)
    assert found, "no token on the page"
    return found.group(1)


def test_the_page_is_in_the_menu_and_empty_until_asked(tmp_path: Path) -> None:
    fetch = fake_fetch({})
    page = client(tmp_path, literature_fetch=fetch).get("/search").text
    assert '<a href="/search">Find papers</a>' in page
    assert "results for" not in page
    assert fetch.asked == []  # type: ignore[attr-defined]


def test_results_show_what_can_be_built_and_what_must_be_uploaded(tmp_path: Path) -> None:
    fetch = fake_fetch({"openalex": openalex(OPEN, CLOSED)})
    page = (
        client(tmp_path, literature_fetch=fetch)
        .get("/search", params={"q": "lithium", "source": "openalex"})
        .text
    )
    assert "2 results" in page
    assert "7 citations" in page
    open_part, closed_part = page.split("A paywalled paper")
    assert "Build this" in open_part and "Build this" not in closed_part
    assert "Publisher page" in closed_part
    assert "https://doi.org/10.1/closed" in closed_part


def test_an_index_that_fails_is_named_on_the_page(tmp_path: Path) -> None:
    fetch = fake_fetch({"openalex": openalex(OPEN)})
    page = client(tmp_path, literature_fetch=fetch).get("/search", params={"q": "x"}).text
    assert "Semantic Scholar did not answer" in page
    assert "arXiv did not answer" in page
    assert "An open paper" in page


def test_build_this_fetches_the_free_pdf_and_starts_a_build(tmp_path: Path) -> None:
    fetch = fake_fetch({"openalex": openalex(OPEN), "repo.example.org": PAPER.read_bytes()})
    app = client(tmp_path, literature_fetch=fetch)
    page = app.get("/search", params={"q": "x", "source": "openalex"}).text
    response = app.post(
        "/search/build", data={"token": token_for(page, "An open paper")}, follow_redirects=False
    )
    assert response.status_code == 303
    job_id = response.headers["location"].rsplit("/", 1)[-1]
    app.app.state.runner.run_pending()  # type: ignore[attr-defined]
    assert app.get(f"/programmes/{job_id}").status_code == 200
    assert (tmp_path / "programmes" / job_id / "An-open-paper.pdf").is_file()


def test_a_free_link_that_gives_a_web_page_is_not_built(tmp_path: Path) -> None:
    fetch = fake_fetch({"openalex": openalex(OPEN), "repo.example.org": b"<html>sign in</html>"})
    app = client(tmp_path, literature_fetch=fetch)
    page = app.get("/search", params={"q": "x", "source": "openalex"}).text
    response = app.post("/search/build", data={"token": token_for(page, "An open paper")})
    assert response.status_code == 502
    assert "web page, not a PDF" in response.text
    assert not list((tmp_path / "programmes").iterdir())


def test_build_only_takes_a_result_the_app_offered(tmp_path: Path) -> None:
    response = client(tmp_path).post("/search/build", data={"token": "made-up"})
    assert response.status_code == 404
    assert "Search again" in response.text


def test_unpaywall_is_offered_only_with_an_email_and_fills_in_the_pdf(tmp_path: Path) -> None:
    fetch = fake_fetch(
        {
            "openalex": openalex(CLOSED),
            "unpaywall": json.dumps(
                {"best_oa_location": {"url_for_pdf": "https://repo.example.org/c.pdf"}}
            ).encode(),
        }
    )
    without = client(tmp_path / "a", literature_fetch=fetch)
    assert "Ask Unpaywall" not in without.get("/search", params={"q": "x"}).text

    app = client(tmp_path / "b", literature_fetch=fetch)
    saved = app.post(f"/settings/keys/{CONTACT_EMAIL}", data={"value": "me@example.org"})
    assert saved.status_code == 200, "saved, and back on the settings page"
    page = app.get("/search", params={"q": "x", "source": "openalex"}).text
    assert "Ask Unpaywall" in page
    fragment = app.post(
        "/search/unpaywall",
        data={"token": token_for(page, "A paywalled paper")},
        headers={"HX-Request": "true"},
    ).text
    assert "Build this" in fragment and "<html" not in fragment
    assert any("email=me%40example.org" in u for u in fetch.asked)  # type: ignore[attr-defined]


def test_keys_saved_in_settings_reach_the_indexes_without_a_restart(tmp_path: Path) -> None:
    sent: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, headers: Mapping[str, str]) -> bytes:
        sent.append((url, dict(headers)))
        return json.dumps({"results": [], "data": []}).encode()

    app = client(tmp_path, literature_fetch=fetch)
    s2_key = "made-up-semantic-scholar-key-0123456789"
    for name, value in (
        ("OPENALEX_API_KEY", "made-up-openalex-1"),
        ("SEMANTIC_SCHOLAR_API_KEY", s2_key),
    ):
        assert app.post(f"/settings/keys/{name}", data={"value": value}).status_code == 200
    app.get("/search", params={"q": "x", "source": ["openalex", "semantic-scholar"]})
    openalex_url = next(u for u, _ in sent if "openalex" in u)
    assert "api_key=made-up-openalex-1" in openalex_url
    assert "mailto" not in openalex_url, "no email is sent unless one is set"
    s2_headers = next(h for u, h in sent if "semanticscholar" in u)
    assert s2_headers.get("x-api-key") == s2_key
