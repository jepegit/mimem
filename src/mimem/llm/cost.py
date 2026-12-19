"""What a build will cost, before it costs it.

Two mechanisms, from the plan's cross-cutting concerns: a ``--dry-run`` that prints the planned
calls and an estimate, and a hard cap that aborts rather than surprising anyone. Both matter more
for a book than for a paper -- a 120 000-word book is ten to fifteen times a paper per full pass,
which is the number that will actually decide the default model per task.

The estimates here are **estimates**, from a token count that is itself approximate. They are
sized to answer "is this two dollars or two hundred", which is the question that changes a
decision, and they are replaced by measurements as soon as a real run has happened -- every
response carries its own usage, and :class:`Ledger` records what was actually spent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mimem.llm.client import Request, Response

#: Rough characters per token for English prose. Deliberately conservative: an underestimate
#: makes a budget cap fire late, which is the wrong direction to be wrong in.
CHARS_PER_TOKEN = 3.6

#: US dollars per million tokens. A table, not a lookup, because it changes and because a wrong
#: number here is visible: it is printed next to the estimate it produced.
PRICES: dict[str, tuple[float, float]] = {
    # model: (input, output)
    "claude-opus-5": (15.0, 75.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-haiku-4-5-20251001": (0.80, 4.0),
}

#: What a cached prefix costs to read, as a fraction of the input price.
CACHE_READ_FACTOR = 0.1

#: Batch requests are half price and not latency-sensitive, which is every bulk task here.
BATCH_FACTOR = 0.5


class BudgetExceededError(RuntimeError):
    """The build would cost more than the cap allows, so it stopped."""


def estimate_tokens(text: str) -> int:
    return max(1, round(len(text) / CHARS_PER_TOKEN))


def price_for(model: str) -> tuple[float, float]:
    """Input and output price per million tokens, falling back to the most expensive listed."""
    if model in PRICES:
        return PRICES[model]
    return max(PRICES.values(), key=lambda p: p[0])


def image_tokens(png: bytes) -> int:
    """Roughly what an image costs, from its pixel dimensions.

    Anthropic's own approximation is width x height / 750. The dimensions come out of the PNG
    header rather than by decoding the image, because this runs in ``--dry-run`` where the point
    is to answer before spending anything.

    Priced as *suffix*, never as cached prefix: an image is the one part of a figure request that
    differs between figures, so it is exactly what the cache cannot serve.
    """
    if len(png) < 24 or png[:8] != PNG_MAGIC:
        return DEFAULT_IMAGE_TOKENS
    width = int.from_bytes(png[16:20], "big")
    height = int.from_bytes(png[20:24], "big")
    if not width or not height:
        return DEFAULT_IMAGE_TOKENS
    return max(1, width * height // 750)


#: What an unreadable image is assumed to cost: a full-width crop at the resolution stage B
#: renders at. Guessing low would make a dry run understate a figure-heavy paper.
DEFAULT_IMAGE_TOKENS = 500

#: The PNG signature, spelled with escapes. Written as literal bytes it has twice been corrupted
#: by a shell heredoc on the way into this file -- see AGENTS.md.
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def estimate(request: Request, *, cached_prefix: bool = False, batch: bool = False) -> float:
    """Estimated dollars for one request."""
    prefix = estimate_tokens(request.system) + estimate_tokens(request.document)
    suffix = estimate_tokens(request.instruction) + sum(
        image_tokens(image) for image in request.images
    )
    output = request.max_tokens // 2  # tasks return a sentence or two, not a full budget

    input_price, output_price = price_for(request.model)
    prefix_price = input_price * (CACHE_READ_FACTOR if cached_prefix else 1.0)
    cost = (prefix * prefix_price + suffix * input_price + output * output_price) / 1_000_000
    return cost * (BATCH_FACTOR if batch else 1.0)


@dataclass
class Plan:
    """What a run intends to do. The ``--dry-run`` report."""

    requests: list[Request] = field(default_factory=list)

    def add(self, request: Request) -> None:
        self.requests.append(request)

    @property
    def by_task(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for request in self.requests:
            out[request.task] = out.get(request.task, 0) + 1
        return out

    def total(self, *, batch: bool = False) -> float:
        """Estimated dollars, assuming the prefix is cached after the first call per document."""
        seen: set[str] = set()
        cost = 0.0
        for request in self.requests:
            key = request.system + request.document
            cost += estimate(request, cached_prefix=key in seen, batch=batch)
            seen.add(key)
        return cost

    def report(self, *, batch: bool = False) -> str:
        if not self.requests:
            return "no model calls planned"
        lines = [f"{n} x {task}" for task, n in sorted(self.by_task.items())]
        model = self.requests[0].model
        return (
            f"{len(self.requests)} call(s) to {model}: {', '.join(lines)}\n"
            f"  estimated ${self.total(batch=batch):.2f}"
            + (" with batching" if batch else "")
            + " -- an estimate, not a quote"
        )


@dataclass
class Ledger:
    """What a run actually spent. Replaces the estimate with a measurement."""

    cap: float | None = None
    spent: float = 0.0
    calls: int = 0
    cached_reads: int = 0
    #: What ``cap`` is measured in: ``"dollars"``, or ``"calls"`` for a subscription provider
    #: (``claude-code``), which has no dollar cost to cap -- its limit is the plan's usage.
    unit: str = "dollars"
    #: Per task: calls, seconds and schema retries. Filled for every live response; it is
    #: the manifest's account of what a subscription run used.
    by_task: dict[str, dict[str, float]] = field(default_factory=dict)

    def record(self, response: Response, task: str = "") -> None:
        if not response.billable:
            return
        stats = self.by_task.setdefault(
            task or "unknown", {"calls": 0, "seconds": 0.0, "schema_retries": 0}
        )
        stats["calls"] += response.attempts
        stats["seconds"] = round(stats["seconds"] + response.seconds, 3)
        stats["schema_retries"] += response.schema_retries
        input_price, output_price = price_for(response.model)
        fresh = max(0, response.input_tokens - response.cached_tokens)
        self.spent += (
            fresh * input_price
            + response.cached_tokens * input_price * CACHE_READ_FACTOR
            + response.output_tokens * output_price
        ) / 1_000_000
        self.calls += response.attempts
        self.cached_reads += response.cached_tokens

    def check(self, upcoming: float = 0.0) -> None:
        """Raise before spending, not after.

        In ``calls`` mode ``upcoming`` is a number of calls. A request can overshoot the cap by
        its own schema retries (at most two extra calls), because they are decided mid-request.
        """
        if self.unit == "calls":
            if self.cap is not None and self.calls + upcoming > self.cap:
                raise BudgetExceededError(
                    f"this build would make {self.calls + upcoming:.0f} Claude call(s), over the "
                    f"{self.cap:.0f}-call cap; raise --budget or use --local"
                )
            return
        if self.cap is not None and self.spent + upcoming > self.cap:
            raise BudgetExceededError(
                f"this build would spend ${self.spent + upcoming:.2f}, over the "
                f"${self.cap:.2f} cap; raise --budget or use --local"
            )

    def upcoming(self, request: Request) -> float:
        """What the next request adds against the cap, in this ledger's unit."""
        return 1.0 if self.unit == "calls" else estimate(request)

    def summary(self) -> str:
        if not self.calls:
            return "no billable calls"
        if self.unit == "calls":
            seconds = sum(t["seconds"] for t in self.by_task.values())
            return f"{self.calls} call(s), {seconds:.0f}s (subscription; no dollar cost)"
        return f"{self.calls} call(s), ${self.spent:.2f} spent, {self.cached_reads} cached tokens"


def budget_unit(client: object) -> str:
    """``"calls"`` or ``"dollars"``, looking through wrappers (cache, recorder) to the transport."""
    seen = 0
    while client is not None and seen < 8:
        unit = getattr(client, "budget_unit", None)
        if isinstance(unit, str):
            return unit
        client = getattr(client, "inner", None)
        seen += 1
    return "dollars"
