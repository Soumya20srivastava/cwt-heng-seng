"""Re-run only the report stage, using the data that is already on disk.

Put this file in the project root (next to run_all.py) and run:

    python3 redo_report.py

It loads pipeline/report_v2.py if that exists, otherwise pipeline/report.py.
Nothing else in the pipeline is touched.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

try:
    from pipeline import report_v2 as report
    print("using : pipeline/report_v2.py")
except ImportError:
    try:
        from pipeline import report
        print("using : pipeline/report.py")
    except ImportError as exc:
        raise SystemExit(f"could not import the report stage: {exc}")

result = report.run({"mode": "live"})
print("written:", result)

html_path = ROOT / "reports" / "report.html"
html_text = html_path.read_text(encoding="utf-8")

badges = re.findall(r'<span class="badge[^"]*">([^<]*)</span>', html_text)
print("headline badge :", badges[0] if badges else "(none found)")
for b in badges[1:]:
    print("source badge   :", b)

sub = re.search(r'<div class="sub">(.*?)</div>', html_text, re.S)
if sub:
    print("subtitle       :", " ".join(sub.group(1).split()))
