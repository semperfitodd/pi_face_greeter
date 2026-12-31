r"""Export every part as a compact mesh for the review page.

uv run --no-project --with trimesh==5.2.6 --with manifold3d==4.0.0 \
    --with scipy --with networkx python review/export_models.py
"""

import base64
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

REVIEW = Path(__file__).parent
sys.path.insert(0, str(REVIEW.parent))
import check_design as design  # noqa: E402

UNITS_PER_MM = 50
PARTS = [
    *(
        "torso",
        "torso_letters",
        "body_door",
        "door_letters",
        "slide_bolts",
        "arms",
        "hands",
        "legs",
    ),
    *("speaker", "speaker_marks", "speaker_plug", "speaker_cable_body", "power_cable_body"),
    *("head_shell", "visor", "head_back", "antenna", "ears", "screen_module", "screen_face"),
    *("camera", "camera_keeper", "screen_cartridge", "pi_cartridge", "pi_keeper", "pi_board"),
    *("pi_plugs", "screen_ribbon", "camera_ribbon", "speaker_cable_head", "power_cable_head"),
]


def encode(name, mesh):
    points = np.round(mesh.triangles.reshape(-1) * UNITS_PER_MM).astype("<i2")
    return json.dumps({"name": name, "mesh": base64.b64encode(points.tobytes()).decode()})


def main():
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(8) as pool:
        out = Path(tmp)
        rows = list(pool.map(lambda n: encode(n, design.export(n, out)), PARTS))
        rows += [encode(f"neck@{t}", design.export("neck", out, t)) for t in (5, 10, 15)]
    (REVIEW / "models.json").write_text("[\n" + ",\n".join(rows) + "\n]\n")
    print(f"{len(rows)} meshes")


if __name__ == "__main__":
    main()
