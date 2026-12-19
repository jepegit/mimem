"""The thin-layer rule: the web app imports public mimem modules only.

PLAN-app's constraint is that the web module "holds no pipeline logic of its own". The cheap,
checkable half of that is what it imports: a page that reached into ``mimem.clean`` or
``mimem.plan`` would be doing a stage's work itself, and the app and the CLI would start to give
different answers about the same programme. If a page needs something new, move it into one of
the public modules below (as ``mimem.explain`` and ``mimem.speak.speak_programme`` were) and
add it here with a reason.

Checked from the source text, not by importing, so it runs on a base install too.
"""

from __future__ import annotations

import ast
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "src" / "mimem" / "web"

#: What the web package may import from mimem, and why each one is public.
ALLOWED = {
    "mimem": "the version string",
    "mimem.pipeline": "build_all and the stage names: the nine stages, as `mimem build` runs them",
    "mimem.speak": "speak_programme and engines: what `mimem speak --format mp3` does",
    "mimem.assistant": "the review store and the workspace the MCP assistant also uses",
    "mimem.assistant.review": "study_session, grade_card, review_status",
    "mimem.assistant.workspace": "the programmes directory layout and slugify",
    "mimem.config": "profiles, listener, settings",
    "mimem.llm": "the Cached client wrapper, as the CLI wraps its clients",
    "mimem.llm.cost": "BudgetExceededError, which `mimem build --budget` also reports",
    "mimem.llm.providers": "make_live_client, shared with the CLI",
    "mimem.llm.reach": "doctor's checks, for the settings page",
    "mimem.llm.claude_code": "status(), public so the app can grey out AI with the reason",
    "mimem.elaborate": "plan_requests, which `mimem elaborate --dry-run` prints",
    "mimem.literature": "paper search and open-access download, which touch no stage",
    "mimem.explain": "what `mimem explain` and `mimem inspect` show",
    "mimem.fieldreport": "what `mimem field-report` writes, for the result page and the job",
    "mimem.recap": "write_recap, which `mimem recap` runs, and the error it raises",
    "mimem.render": "artefact file names",
    "mimem.lint": "lint report types",
    "mimem.ir": "reading script.json and doc.ir.json",
}


def _mimem_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.split(".")[0] == "mimem")
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.level == 0
            and node.module.split(".")[0] == "mimem"
        ):
            found.add(node.module)
    return found


def test_the_web_package_exists() -> None:
    assert (WEB / "app.py").exists()


def test_the_web_package_imports_only_public_modules() -> None:
    offending: dict[str, set[str]] = {}
    for path in WEB.rglob("*.py"):
        bad = {
            m for m in _mimem_imports(path) if m not in ALLOWED and not m.startswith("mimem.web")
        }
        if bad:
            offending[path.name] = bad
    assert not offending, f"the web layer reached past the public API: {offending}"


def test_the_stage_internals_are_never_imported() -> None:
    """Belt and braces, naming the modules the rule is really about."""
    internals = ("mimem.clean", "mimem.triage", "mimem.plan", "mimem.concepts", "mimem.ingest")
    for path in WEB.rglob("*.py"):
        for module in _mimem_imports(path):
            assert not module.startswith(internals), f"{path.name} imports {module}"
