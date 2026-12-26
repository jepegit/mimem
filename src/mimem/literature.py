"""Find papers in free scholarly indexes, and fetch the ones that are legally free to read.

Three indexes, none of which needs an API key: OpenAlex, Semantic Scholar and arXiv. Unpaywall
is asked too, but only when a contact email has been set, because its terms ask every caller for
one and mimem will not send the user's address anywhere they did not put it themselves.

**Only open-access copies are fetched.** A PDF link comes from an index's own open-access field
(OpenAlex ``best_oa_location``, Semantic Scholar ``openAccessPdf``, every arXiv paper, Unpaywall
``url_for_pdf``) and from nowhere else. Nothing here guesses a publisher URL, follows a landing
page looking for a download button, or retries a refused request in another way: a paywalled
paper gets a link to its publisher page and the reader uploads their own copy.

The HTTP call is one injectable function, so tests never reach the network.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from mimem import __version__

#: Generic on purpose: no address, no machine name. A contact email is added only when set.
USER_AGENT = f"mimem/{__version__} (+https://github.com/jepegit/mimem)"

#: Optional settings, read from the environment. None of them is needed to search.
CONTACT_EMAIL_ENV = "MIMEM_CONTACT_EMAIL"
OPENALEX_KEY_ENV = "OPENALEX_API_KEY"
SEMANTIC_SCHOLAR_KEY_ENV = "SEMANTIC_SCHOLAR_API_KEY"

OPENALEX = "openalex"
SEMANTIC_SCHOLAR = "semantic-scholar"
ARXIV = "arxiv"
SOURCES = (OPENALEX, SEMANTIC_SCHOLAR, ARXIV)
SOURCE_NAMES = {OPENALEX: "OpenAlex", SEMANTIC_SCHOLAR: "Semantic Scholar", ARXIV: "arXiv"}

#: Results asked of each index. Enough to choose from without paging.
PER_SOURCE = 10

HTTP_TIMEOUT = 20.0

#: The same cap as an upload: a fetched PDF becomes an upload.
MAX_PDF_BYTES = 50 * 1024 * 1024

_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV = "{http://arxiv.org/schemas/atom}"

#: ``fetch(url, headers)`` returns the response body, or raises ``OSError`` (``URLError`` and
#: ``HTTPError`` are both ``OSError``) or ``ValueError``.
Fetch = Callable[[str, Mapping[str, str]], bytes]


class LiteratureError(Exception):
    """A search or a download that did not work, worded for the person who asked."""


@dataclass(frozen=True)
class SearchConfig:
    contact_email: str | None = None
    openalex_key: str | None = None
    semantic_scholar_key: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> SearchConfig:
        env = os.environ if environ is None else environ
        return cls(
            contact_email=env.get(CONTACT_EMAIL_ENV) or None,
            openalex_key=env.get(OPENALEX_KEY_ENV) or None,
            semantic_scholar_key=env.get(SEMANTIC_SCHOLAR_KEY_ENV) or None,
        )

    @property
    def can_ask_unpaywall(self) -> bool:
        return self.contact_email is not None


@dataclass(frozen=True)
class Paper:
    title: str
    authors: tuple[str, ...] = ()
    year: int | None = None
    abstract: str = ""
    #: ``None`` when the index does not count citations (arXiv), which is not the same as zero.
    citations: int | None = None
    doi: str | None = None
    #: Where a person reads about the paper: the DOI resolver, or the index's own page.
    landing_url: str | None = None
    #: A legally free PDF, from an open-access field. ``None`` means none was found.
    pdf_url: str | None = None
    venue: str | None = None
    found_in: tuple[str, ...] = ()

    @property
    def link(self) -> str | None:
        return f"https://doi.org/{self.doi}" if self.doi else self.landing_url


@dataclass
class SearchResult:
    query: str
    papers: list[Paper] = field(default_factory=list)
    #: Index name to what went wrong. An index that failed is reported, never just absent.
    failures: dict[str, str] = field(default_factory=dict)


def http_get(url: str, headers: Mapping[str, str]) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        data: bytes = response.read(MAX_PDF_BYTES + 1)
        return data


# -- the indexes ------------------------------------------------------------------------------


def search_openalex(query: str, config: SearchConfig, fetch: Fetch, limit: int) -> list[Paper]:
    params = {
        "search": query,
        "per-page": str(limit),
        "select": ",".join(
            (
                "id",
                "doi",
                "display_name",
                "publication_year",
                "authorships",
                "cited_by_count",
                "abstract_inverted_index",
                "best_oa_location",
                "primary_location",
            )
        ),
    }
    if config.contact_email:
        params["mailto"] = config.contact_email
    if config.openalex_key:
        params["api_key"] = config.openalex_key
    data = _json(fetch(f"https://api.openalex.org/works?{urllib.parse.urlencode(params)}", {}))
    papers = []
    for work in data.get("results") or []:
        best = work.get("best_oa_location") or {}
        primary = work.get("primary_location") or {}
        source = primary.get("source") or {}
        papers.append(
            Paper(
                title=_clean(work.get("display_name")),
                authors=tuple(
                    _clean((a.get("author") or {}).get("display_name"))
                    for a in work.get("authorships") or []
                ),
                year=work.get("publication_year"),
                abstract=_uninvert(work.get("abstract_inverted_index")),
                citations=work.get("cited_by_count"),
                doi=_doi(work.get("doi")),
                landing_url=_web(primary.get("landing_page_url") or work.get("id")),
                pdf_url=_web(best.get("pdf_url")),
                venue=source.get("display_name") or None,
                found_in=(OPENALEX,),
            )
        )
    return papers


def search_semantic_scholar(
    query: str, config: SearchConfig, fetch: Fetch, limit: int
) -> list[Paper]:
    params = {
        "query": query,
        "limit": str(limit),
        "fields": "title,authors,year,abstract,citationCount,externalIds,openAccessPdf,url,venue",
    }
    headers = {"x-api-key": config.semantic_scholar_key} if config.semantic_scholar_key else {}
    url = f"https://api.semanticscholar.org/graph/v1/paper/search?{urllib.parse.urlencode(params)}"
    data = _json(fetch(url, headers))
    papers = []
    for item in data.get("data") or []:
        ids = item.get("externalIds") or {}
        open_pdf = item.get("openAccessPdf") or {}
        papers.append(
            Paper(
                title=_clean(item.get("title")),
                authors=tuple(_clean(a.get("name")) for a in item.get("authors") or []),
                year=item.get("year"),
                abstract=_clean(item.get("abstract")),
                citations=item.get("citationCount"),
                doi=_doi(ids.get("DOI")),
                landing_url=_web(item.get("url")),
                # An empty string here is common: Semantic Scholar knows the paper is open but
                # holds no link for it.
                pdf_url=_web(open_pdf.get("url")),
                venue=item.get("venue") or None,
                found_in=(SEMANTIC_SCHOLAR,),
            )
        )
    return papers


def search_arxiv(query: str, config: SearchConfig, fetch: Fetch, limit: int) -> list[Paper]:
    # Each word on its own: arXiv reads `all:lithium anode` as `all:lithium` OR a bare `anode`.
    terms = " AND ".join(f"all:{word}" for word in query.split())
    params = {"search_query": terms, "start": "0", "max_results": str(limit)}
    url = f"https://export.arxiv.org/api/query?{urllib.parse.urlencode(params)}"
    try:
        root = ET.fromstring(fetch(url, {}))
    except ET.ParseError as exc:
        raise ValueError(f"arXiv sent something that is not a feed ({exc})") from exc
    papers = []
    for entry in root.iter(f"{_ATOM}entry"):
        links = {
            link.get("title") or link.get("rel"): link.get("href")
            for link in entry.iter(f"{_ATOM}link")
        }
        published = entry.findtext(f"{_ATOM}published") or ""
        papers.append(
            Paper(
                title=_clean(entry.findtext(f"{_ATOM}title")),
                authors=tuple(
                    _clean(a.findtext(f"{_ATOM}name")) for a in entry.iter(f"{_ATOM}author")
                ),
                year=int(published[:4]) if published[:4].isdigit() else None,
                abstract=_clean(entry.findtext(f"{_ATOM}summary")),
                doi=_doi(entry.findtext(f"{_ARXIV}doi")),
                landing_url=_web(links.get("alternate") or entry.findtext(f"{_ATOM}id")),
                # Every arXiv paper is free to read: the preprint is the point of arXiv.
                pdf_url=_web(links.get("pdf")),
                venue="arXiv",
                found_in=(ARXIV,),
            )
        )
    return papers


_SEARCHERS: dict[str, Callable[[str, SearchConfig, Fetch, int], list[Paper]]] = {
    OPENALEX: search_openalex,
    SEMANTIC_SCHOLAR: search_semantic_scholar,
    ARXIV: search_arxiv,
}


def search(
    query: str,
    sources: Iterable[str] = SOURCES,
    *,
    config: SearchConfig | None = None,
    fetch: Fetch = http_get,
    limit: int = PER_SOURCE,
) -> SearchResult:
    """Ask each index in turn and merge what comes back. One failing index does not stop the
    others: its failure is recorded so the page can say which results are missing."""
    config = config or SearchConfig.from_env()
    result = SearchResult(query=query.strip())
    if not result.query:
        return result
    found: list[Paper] = []
    for source in sources:
        if source not in _SEARCHERS:
            raise ValueError(f"no index called {source!r}; choose from {', '.join(SOURCES)}")
        try:
            found.extend(_SEARCHERS[source](result.query, config, fetch, limit))
        except (OSError, ValueError) as exc:
            result.failures[source] = _reason(exc) + _credentials_hint(source, config, exc)
    result.papers = merge(found)
    return result


def merge(papers: Iterable[Paper]) -> list[Paper]:
    """One entry per paper, in the order first seen. The same paper from two indexes is matched
    by DOI, else by title, and keeps the best of each: the higher citation count, the longer
    abstract, any free PDF."""
    merged: list[Paper] = []
    where: dict[str, int] = {}
    for paper in papers:
        if not paper.title:
            continue
        at = next((where[k] for k in _keys(paper) if k in where), None)
        if (
            at is not None
            and None not in (paper.doi, merged[at].doi)
            and paper.doi != merged[at].doi
        ):
            # Two papers with one title and different DOIs ("Editorial", "Erratum") are two.
            at = None
        if at is None:
            merged.append(paper)
            at = len(merged) - 1
        else:
            merged[at] = _combine(merged[at], paper)
        for key in _keys(merged[at]):
            where.setdefault(key, at)
    return merged


def _keys(paper: Paper) -> list[str]:
    # The title as well as the DOI: arXiv often has no DOI for the preprint of a paper the other
    # indexes know by its published DOI.
    keys = [f"title:{_title_key(paper.title)}"]
    if paper.doi:
        keys.append(f"doi:{paper.doi}")
    return keys


def _combine(a: Paper, b: Paper) -> Paper:
    citations = [c for c in (a.citations, b.citations) if c is not None]
    return replace(
        a,
        authors=a.authors or b.authors,
        year=a.year or b.year,
        abstract=a.abstract if len(a.abstract) >= len(b.abstract) else b.abstract,
        citations=max(citations) if citations else None,
        doi=a.doi or b.doi,
        landing_url=a.landing_url or b.landing_url,
        pdf_url=a.pdf_url or b.pdf_url,
        venue=a.venue or b.venue,
        found_in=a.found_in + tuple(s for s in b.found_in if s not in a.found_in),
    )


# -- open access ------------------------------------------------------------------------------


def unpaywall_pdf(doi: str, config: SearchConfig, fetch: Fetch = http_get) -> str | None:
    """The free PDF Unpaywall knows of for this DOI, or ``None``. Needs a contact email."""
    if not config.contact_email:
        raise LiteratureError(
            f"Unpaywall asks for a contact email; set {CONTACT_EMAIL_ENV} to use it."
        )
    url = (
        f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi, safe='/')}"
        f"?{urllib.parse.urlencode({'email': config.contact_email})}"
    )
    try:
        data = _json(fetch(url, {}))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise LiteratureError(f"Unpaywall did not answer: {_reason(exc)}") from exc
    except (OSError, ValueError) as exc:
        raise LiteratureError(f"Unpaywall did not answer: {_reason(exc)}") from exc
    best = data.get("best_oa_location") or {}
    return _web(best.get("url_for_pdf"))


def download_pdf(url: str, fetch: Fetch = http_get, max_bytes: int = MAX_PDF_BYTES) -> bytes:
    """Fetch an open-access PDF. Anything that is not a PDF is refused rather than guessed at:
    a repository that answers with a landing page or a login form is telling us the file is not
    there to take, and the reader should open the link themselves."""
    if _web(url) is None:
        raise LiteratureError(f"{url!r} is not a web address.")
    try:
        data = fetch(url, {"Accept": "application/pdf"})
    except (OSError, ValueError) as exc:
        raise LiteratureError(f"the free copy could not be fetched: {_reason(exc)}") from exc
    if len(data) > max_bytes:
        raise LiteratureError(f"the PDF is larger than the {max_bytes // (1024 * 1024)} MB limit.")
    # Some servers put a byte-order mark or whitespace first; the marker must be near the start.
    if b"%PDF-" not in data[:1024]:
        raise LiteratureError(
            "the link gave a web page, not a PDF. Open it in your browser, save the PDF if one "
            "is offered, and upload it."
        )
    return data


def pdf_filename(paper: Paper) -> str:
    words = re.sub(r"[^A-Za-z0-9]+", "-", paper.title).strip("-")[:60].strip("-")
    return f"{words or 'paper'}.pdf"


# -- helpers ----------------------------------------------------------------------------------


def _json(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        # A proxy's HTML error page is the usual cause.
        raise ValueError("the answer was not JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("the answer was not a JSON object")
    return data


def _credentials_hint(source: str, config: SearchConfig, exc: BaseException) -> str:
    """What to check when an index refuses us and we sent it something you saved.

    OpenAlex answers a contact address it does not accept with a bare 403, so the search looked
    broken when the fix was one field in Settings. Says "may", because a refusal does not say why.
    """
    if not isinstance(exc, urllib.error.HTTPError) or exc.code not in (401, 403):
        return ""
    sent = []
    if source == OPENALEX and config.openalex_key:
        sent.append("OpenAlex key")
    if source == OPENALEX and config.contact_email:
        sent.append("contact email")
    if source == SEMANTIC_SCHOLAR and config.semantic_scholar_key:
        sent.append("Semantic Scholar key")
    return f". It may not accept your {' or '.join(sent)}: check Settings" if sent else ""


def _reason(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return "too many requests just now (429); try again in a minute"
        return f"HTTP {exc.code} {exc.reason}"
    if isinstance(exc, urllib.error.URLError):
        return f"could not connect ({exc.reason})"
    return str(exc) or type(exc).__name__


def _clean(text: object) -> str:
    return " ".join(str(text).split()) if text else ""


def _doi(value: object) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    text = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", text, flags=re.IGNORECASE)
    return text.lower() or None


def _web(url: object) -> str | None:
    """A link to show or fetch, or ``None``. The indexes are data from strangers: a
    ``javascript:`` address in a PDF field would otherwise become a live link on the page."""
    if not url:
        return None
    text = str(url).strip()
    return text if urllib.parse.urlsplit(text).scheme in ("http", "https") else None


def _title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _uninvert(index: object) -> str:
    """OpenAlex stores an abstract as word -> positions, for licensing reasons."""
    if not isinstance(index, dict):
        return ""
    positions: dict[int, str] = {}
    for word, places in index.items():
        for place in places or []:
            positions[int(place)] = str(word)
    return " ".join(positions[i] for i in sorted(positions))
