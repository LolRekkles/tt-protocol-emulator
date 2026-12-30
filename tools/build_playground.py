#!/usr/bin/env python3
"""Put the example programs where the playground page can read them.

    python3 tools/build_playground.py              # refresh playground/programs.js
    python3 tools/build_playground.py out.html     # also write everything as one file, to share
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PG = ROOT / "playground"


def programs_js() -> str:
    src = {p.stem: p.read_text() for p in sorted((ROOT / "programs").glob("*.pasm"))}
    return ("// Generated from programs/*.pasm by tools/build_playground.py\n"
            "(typeof module !== \"undefined\" ? module.exports : (window.PE = window.PE || {})).programs = "
            + json.dumps(src, indent=1).replace("</", "<\\/") + ";\n")


def standalone() -> str:
    html = (PG / "index.html").read_text()
    html = re.sub(r'<link rel="stylesheet" href="([\w.]+)">',
                  lambda m: f"<style>\n{(PG / m[1]).read_text()}</style>", html)
    return re.sub(r'<script src="([\w.]+)"></script>',
                  lambda m: f"<script>\n{(PG / m[1]).read_text()}</script>", html)


if __name__ == "__main__":
    (PG / "programs.js").write_text(programs_js())
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(standalone())
