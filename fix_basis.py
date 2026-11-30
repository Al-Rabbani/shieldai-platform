from pathlib import Path
import ast
p = Path("/opt/gds-os/scripts/ops/assess_compliance.py")
s = p.read_text()
old = "adopted rather than assessed. Measured 30 Nov 2026: 4 critical suppliers, all four complete."
new = "adopted rather than assessed. Measured 30 Nov 2026: 5 critical suppliers, all five complete."
assert s.count(old) == 1, "basis anchor not found"
s = s.replace(old, new, 1)
p.write_text(s); ast.parse(s)
print("basis now states the measured count (5 critical, not the 4 I assumed)")
