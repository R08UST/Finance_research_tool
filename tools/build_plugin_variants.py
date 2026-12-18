# -*- coding: utf-8 -*-
"""DEPRECATED (frozen) for single-user v0.4.

v0.4 ships a single two-layer ``fin-*`` skill pack at the repository root
(``skills/``). Split plugin variants (``finance-data`` / ``finance-portfolio``)
are no longer maintained and refuse to build so release pipelines cannot
accidentally regenerate stale variant copies.

Use ``tools/package_skills.py`` to build per-skill zips (``dist/skills/``).
This stub exists only to fail loudly for old invocations.
"""

from __future__ import annotations

import sys
from typing import List

MESSAGE = (
    "tools/build_plugin_variants.py is frozen/deprecated as of v0.4: "
    "plugin variants are no longer built. Use `python tools/package_skills.py` "
    "to package the top-level `skills/fin-*` tree into `dist/skills/`."
)


def main(argv: List[str] | None = None) -> int:
    print(MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
