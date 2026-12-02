"""Write the docs pages that come from the code into ``web/docs/.generated/``, which git ignores. Today that is the CLI
reference. The docs app runs this when ``dev`` and ``build`` start; run it by hand with
``uv run scripts/generate_docs.py``."""

import os
import re
import subprocess
import sys
from pathlib import Path


class CliReference:
    """The CLI reference page, made by Typer's Markdown docs from ``vxl.cli.main``."""

    PAGE = Path(__file__).resolve().parents[1] / "web" / "docs" / ".generated" / "reference" / "cli.md"

    def write(self) -> None:
        """Write the page, replacing the last one."""
        docs = subprocess.run(
            [sys.executable, "-m", "typer", "vxl.cli.main", "utils", "docs", "--name", "vxl", "--title", "CLI"],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "COLUMNS": "120", "NO_COLOR": "1"},
        ).stdout
        # Typer writes each usage line as a console block with a "$" prompt, and a required argument in braces. The docs
        # app draws its own prompt, and the page writes a required argument bare, as POSIX usage lines do: `NAME`.
        docs = docs.replace("```console\n$ ", "```bash\n")
        docs = re.sub(r"^(vxl .*)$", lambda line: re.sub(r"\{([A-Z_]+)\}", r"\1", line[1]), docs, flags=re.MULTILINE)
        self.PAGE.parent.mkdir(parents=True, exist_ok=True)
        self.PAGE.write_text(f"{docs.strip()}\n", encoding="utf-8")


if __name__ == "__main__":
    CliReference().write()
