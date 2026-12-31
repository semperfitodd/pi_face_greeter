r"""Write every part as an STL, already turned the way it prints, into prints/ (gitignored).

uv run --no-project --with trimesh==5.2.6 --with manifold3d==4.0.0 \
    --with scipy --with networkx python export_prints.py
"""

import math
from itertools import combinations
from pathlib import Path

import check_design as design
import trimesh

PRINTS = Path(__file__).parent / "prints"
# Second-color inlays keep their host's position, so the slicer can load the pair as one object.
INLAYS = {"torso": "torso_letters", "body_door": "door_letters", "head_shell": "visor"}
# Part: turn (None = as it prints for real), side to keep (0 = all), corner on the fit test plate.
FIT_PLATE = {
    "fit_body": (90, 0, (0, 0)),
    "fit_door": (-90, 0, (75, 0)),
    "fit_head": (90, 0, (0, 105)),
    "fit_back": (-90, 0, (75, 105)),
    "fit_neck": (90, 0, (75, 158)),
    "arms": (90, -1, (150, 0)),
    "hands": (None, -1, (150, 75)),
    "slide_bolts": (90, -1, (150, 110)),
    "fit_pin": (90, 0, (150, 132)),
}


def main():
    PRINTS.mkdir(exist_ok=True)
    for name in (*design.SPIN, "hands"):
        host = design.turned(name, design.export(name, PRINTS))
        to_bed = -host.bounds[0]
        parts = {name: host}
        if name in INLAYS:
            inlay = design.export(INLAYS[name], PRINTS)
            turn = math.radians(design.SPIN[name])
            inlay.apply_transform(trimesh.transformations.rotation_matrix(turn, [1, 0, 0]))
            to_bed[2] = -min(host.bounds[0][2], inlay.bounds[0][2])
            parts[INLAYS[name]] = inlay
        for part, mesh in parts.items():
            mesh.apply_translation(to_bed)
            mesh.export(PRINTS / f"{part}.stl")
            (PRINTS / f"{part}-10.stl").unlink()

    export_fit_plate()


def export_fit_plate():
    pieces = []
    for name, (degrees, side, corner) in FIT_PLATE.items():
        mesh = design.export(name, PRINTS)
        (PRINTS / f"{name}-10.stl").unlink()
        mesh = design.half(mesh, side) if side else mesh
        if degrees is None:
            mesh = design.turned(name, mesh)
        else:
            turn = trimesh.transformations.rotation_matrix(math.radians(degrees), [1, 0, 0])
            mesh.apply_transform(turn)
        mesh.apply_translation([*corner, 0] - mesh.bounds[0])
        if mesh.body_count != 1 or not mesh.is_watertight:
            raise SystemExit(f"{name} is not one solid piece")
        pieces.append(mesh)
    for a, b in combinations(pieces, 2):
        if (a.bounds[0][:2] < b.bounds[1][:2]).all() and (b.bounds[0][:2] < a.bounds[1][:2]).all():
            raise SystemExit("two fit test pieces overlap on the plate")
    plate = trimesh.util.concatenate(pieces)
    print("fit plate", plate.extents.round())
    plate.export(PRINTS / "fit_plate.stl")


if __name__ == "__main__":
    main()
