r"""Height and tipping force at every tilt, for the review page.

uv run --no-project --with trimesh==5.2.6 --with manifold3d==4.0.0 \
    --with scipy --with networkx python review/export_sizes.py
"""

import json
import sys
import tempfile
from pathlib import Path

REVIEW = Path(__file__).parent
sys.path.insert(0, str(REVIEW.parent))
import check_design as design  # noqa: E402


def main():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        parts = {n: design.export(n, out) for n in design.BODY + design.HEAD}
        rows = []
        for tilt in (5, 10, 15):
            parts["neck"] = design.export("neck", out, tilt)
            placed = design.place(parts, tilt)
            top = design.LEGS + placed["head_shell"].bounds[1][2]
            (_, tip, _), (_, weighted, _) = (design.tipping(placed, g) for g in (0, 370))
            row = {"option": str(tilt), "height": round(top)}
            rows.append({**row, "tip": round(float(tip), 1), "weighted": round(float(weighted), 1)})
    (REVIEW / "sizes.json").write_text("[\n" + ",\n".join(json.dumps(r) for r in rows) + "\n]\n")
    print(*rows, sep="\n")


if __name__ == "__main__":
    main()
