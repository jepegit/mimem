"""The local web app: ``mimem serve``.

Upload a document, watch the nine stages run, download the script for any text-to-speech app or
play the narrated programme in the page, then come back to study its cards. Every page is a thin
view over the same public functions the CLI uses; see ``docs/building/web.md``.

Needs the ``web`` extra (``pip install "mimem[web]"``).
"""

from mimem.web.app import create_app
from mimem.web.settings import WebSettings

__all__ = ["WebSettings", "create_app"]
