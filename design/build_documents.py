"""Builds the Word and PDF copies of the design documents into docs/.

    python design/build_documents.py

Needs pandoc and Google Chrome (both run locally; nothing is uploaded).
"""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DESIGN = Path(__file__).resolve().parent
ROOT = DESIGN.parent
OUT = ROOT / "docs"
sys.path[:0] = [str(ROOT), str(ROOT / "notebooks")]

from notebook_support import graph_svg

from design.target_workflow import build_target_workflow

DOCUMENTS = {
    "ARCHITECTURE.md": "Event-Creation-Agent-Architecture_v2",
    "PLAYBOOK.md": "LGPSM_Agentic_AI_Implementation_Playbook_v2",
}
STYLE = """<style>
  @page { size: A4; margin: 17mm 15mm; }
  html { background: #fff; }
  body { font-family: Inter, "Noto Sans", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1a2036; max-width: none; padding: 0; margin: 0; }
  h1, h2, h3 { color: #000b2c; break-after: avoid; }
  h1 { font-size: 15pt; border-bottom: 2px solid #1f65ff; padding-bottom: 3px; margin-top: 20px; }
  h2 { font-size: 12.5pt; }
  header h1.title { font-size: 21pt; border: 0; color: #1f65ff; margin-bottom: 2px; }
  header p.subtitle { margin-top: 0; color: #4a5470; }
  table { width: 100%; border-collapse: collapse; font-size: 9.5pt; margin: 8px 0; }
  th, td { border: 1px solid #d6deef; padding: 5px 7px; text-align: left; vertical-align: top; }
  th { background: #eef3ff; }
  tr { break-inside: avoid; }
  blockquote { margin: 6px 0; padding: 8px 12px; background: #f5f7fc; border-left: 3px solid #1f65ff; }
  code { font-size: 9pt; background: #f2f4f9; padding: 0 2px; overflow-wrap: anywhere; }
  img { display: block; margin: 8px auto; max-height: 235mm; }
  figcaption { display: none; }
</style>
"""


def run(*command: str) -> None:
    subprocess.run(command, check=True, capture_output=True, timeout=180)


def target_picture(workdir: Path) -> None:
    """Draws design/target-workflow.png from the graph in target_workflow.py."""
    svg = workdir / "target.svg"
    svg.write_text(graph_svg(build_target_workflow(), xray=True))
    width, height = re.search(r'width="(\d+)" height="(\d+)"', svg.read_text()).groups()
    run("google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=2",
        f"--user-data-dir={workdir / 'chrome'}", f"--window-size={width},{height}", f"--screenshot={DESIGN / 'target-workflow.png'}", svg.as_uri())


def main() -> None:
    OUT.mkdir(exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="agent-docs-"))
    try:
        target_picture(workdir)
        style = workdir / "style.html"
        style.write_text(STYLE)
        for source, name in DOCUMENTS.items():
            run("pandoc", str(DESIGN / source), "-o", str(OUT / f"{name}.docx"), f"--resource-path={DESIGN}")
            html = workdir / f"{name}.html"
            run("pandoc", str(DESIGN / source), "-s", "-o", str(html), "--embed-resources", f"--resource-path={DESIGN}", "-H", str(style))
            run("google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
                f"--user-data-dir={workdir / 'chrome'}", f"--print-to-pdf={OUT / f'{name}.pdf'}", html.as_uri())
            print("built", name)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
