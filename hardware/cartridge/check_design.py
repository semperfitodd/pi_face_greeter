r"""Fit, assembly, locking, tipping and overhang checks for cartridge.scad.

uv run --no-project --with trimesh==5.2.6 --with manifold3d==4.0.0 \
    --with scipy --with networkx python check_design.py
"""

import math
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path

import numpy as np
import trimesh

SOURCE = Path(__file__).parent / "cartridge.scad"
BODY = [
    *("torso", "body_door", "slide_bolts", "arms", "hands", "legs", "neck"),
    *("speaker", "speaker_plug", "speaker_cable_body", "power_cable_body"),
]
HEAD = [
    *("head_shell", "head_back", "antenna", "ears", "screen_cartridge", "pi_cartridge"),
    *("pi_keeper", "camera_keeper", "screen_module", "camera", "pi_board", "pi_plugs", "ai_board"),
    *("screen_ribbon", "camera_ribbon", "speaker_cable_head", "power_cable_head"),
]
# Cable: its parts, its length in mm, and the slack wanted for plugging in and small errors.
CABLES = {
    "screen ribbon": (("screen_ribbon",), 160, 30),
    "camera ribbon": (("camera_ribbon",), 200, 30),
    "speaker cable (1 ft)": (("speaker_cable_head", "speaker_cable_body"), 305, 60),
    "power lead, inside her": (("power_cable_head", "power_cable_body"), 1200, 700),
}
FLEXIBLE = {part for parts, _, _ in CABLES.values() for part in parts}
HARDWARE = {"speaker": 250, "screen_module": 120, "pi_board": 110, "camera": 4}
NOT_WEIGHED = {"speaker_plug", "pi_plugs", "ai_board", *FLEXIBLE}
SLICED = {  # grams from Creality Print: K2, 0.20 mm layers, 3 walls, 15% infill
    **{"torso": 174, "body_door": 68, "head_shell": 166, "head_back": 83, "legs": 143, "neck": 22},
    **{"hands": 13, "arms": 27, "ears": 15, "antenna": 6, "slide_bolts": 4},
    **{"screen_cartridge": 15, "pi_cartridge": 17, "pi_keeper": 2, "camera_keeper": 1},
}
CLASH_MM3 = 0.5
SHOULDER, NECK, PIVOT, LEGS, HEEL, HALF_STANCE = 144, 16, 37, 36, 114, 78
SCREEN_Z = 51
# The camera's locating pins and flexing jaws press into the board on purpose.
SNUG = {frozenset(("head_shell", "camera")): 6.0, frozenset(("head_shell", "camera_keeper")): 1.0}
SNUG[frozenset(("pi_cartridge", "pi_board"))] = 1.0
SNUG[frozenset(("pi_cartridge", "pi_keeper"))] = 1.0
SPIN = {  # degrees about X that put the printing side on the bed
    **{"torso": 90, "head_shell": 90, "arms": 90, "ears": 90, "neck": 90},
    **{"body_door": -90, "head_back": -90, "legs": 0, "antenna": 90, "screen_cartridge": -90},
    **{"pi_cartridge": 90, "slide_bolts": 90, "camera_keeper": -90, "pi_keeper": -90},
}
PAIRS = ("arms", "hands", "ears", "slide_bolts")

transforms = trimesh.transformations


def export(part, out, tilt=10):
    path = out / f"{part}-{tilt}.stl"
    command = ["openscad", "--backend=manifold", "--export-format=binstl", "-o", path]
    done = subprocess.run(
        [*command, f'-Dpart="{part}"', f"-Dtilt={tilt}", SOURCE], capture_output=True, text=True
    )
    if done.returncode:
        sys.exit(f"{part}: {done.stderr}")
    mesh = trimesh.load(path)
    if not mesh.is_volume:
        sys.exit(f"{part} is not a clean solid")
    mesh.metadata["length"] = sum(map(int, re.findall(r"length \w+ (\d+)", done.stderr)))
    return mesh


def overlap(a, b):
    if np.any(a.bounds[0] > b.bounds[1]) or np.any(b.bounds[0] > a.bounds[1]):
        return 0.0
    return trimesh.boolean.intersection([a, b], engine="manifold").volume


def moved(mesh, offset):
    copy = mesh.copy()
    copy.apply_translation(offset)
    return copy


def head_pose(tilt):
    return (
        transforms.translation_matrix([0, PIVOT, SHOULDER + NECK])
        @ transforms.rotation_matrix(-math.radians(tilt), [1, 0, 0])
        @ transforms.translation_matrix([0, -PIVOT, 0])
    )


def place(parts, tilt):
    """Body frame, z = 0 at the hips."""
    placed = {}
    for name, mesh in parts.items():
        mesh = mesh.copy()
        if name in HEAD:
            mesh.apply_transform(head_pose(tilt))
        elif name == "neck":
            mesh.apply_translation([0, 0, SHOULDER])
        placed[name] = mesh
    return placed


class Report:
    def __init__(self):
        self.failures = 0

    def line(self, good, text):
        self.failures += not good
        print(f"  {'ok  ' if good else 'FAIL'} {text}")

    def slides(self, what, movers, fixed, direction, distance):
        worst = max(
            (overlap(moved(m, np.multiply(direction, d)), f), d)
            for m in movers
            for f in fixed
            for d in np.arange(2, distance, 3)
        )
        self.line(worst[0] < CLASH_MM3, f"{what} ({worst[0]:.1f} mm3 at {worst[1]} mm)")

    def held(self, what, mesh, offset, by):
        self.line(overlap(moved(mesh, offset), by) > CLASH_MM3, f"{what} is held")


def half(mesh, side):
    pieces = [p for p in mesh.split() if p.center_mass[0] * side > 0]
    return trimesh.util.concatenate(pieces)


def check_assembly(report, own, placed, tilt):
    """`own` holds parts in the frame they are drawn in, `placed` in the body frame."""
    rear, up = [0, 1, 0], [0, 0, 1]
    torso, shell, neck = placed["torso"], own["head_shell"], placed["neck"]
    neck_in_head = neck.copy()
    neck_in_head.apply_transform(np.linalg.inv(head_pose(tilt)))
    pi = [own[n] for n in ("pi_cartridge", "pi_board", "pi_keeper", "pi_plugs")]
    screen = [own["screen_module"], own["screen_cartridge"]]
    head = [placed[n] for n in HEAD if n != "ai_board" and n not in FLEXIBLE]
    left_bolt, right_bolt = (half(placed["slide_bolts"], s) for s in (1, -1))
    unlocked = [moved(left_bolt, [-10, 0, 0]), moved(right_bolt, [10, 0, 0])]
    door = placed["body_door"]

    report.slides("legs slide in", [placed["legs"]], [torso], rear, 80)
    report.slides("arms slide in", [placed["arms"], placed["hands"]], [torso], rear, 80)
    report.slides("ears slide in", [own["ears"]], [shell], rear, 80)
    report.slides("screen slides in", screen, [shell, own["camera"]], rear, 90)
    camera = [own["camera"], own["camera_keeper"]]
    report.slides("Pi and its plugs slide in", pi, [shell, *camera, *screen], rear, 90)
    report.slides("neck slides into head", [neck_in_head], [shell], rear, 60)
    report.slides("head back closes", [own["head_back"]], [shell, *pi], rear, 40)
    report.slides("antenna drops in", [own["antenna"]], [shell, own["head_back"], *pi], up, 140)
    report.slides("head slides onto body", [neck, *head], [torso, placed["arms"]], rear, 70)
    blockers = [torso, neck, placed["legs"], placed["head_shell"], placed["head_back"]]
    cable = [placed["speaker"], placed["speaker_plug"]]
    report.slides("speaker and cable slide in last", cable, blockers, rear, 100)
    around = [placed[n] for n in ("speaker", "arms", "legs", "head_back", "head_shell")]
    report.slides("door closes, bolts open", [door, *unlocked], [torso, neck, *around], rear, 40)
    clear = max(overlap(b, door) for b in unlocked)
    report.line(clear < CLASH_MM3, "bolts rest in the open position")
    loading = overlap(moved(left_bolt, [-19.95, -9, 0]), door)
    report.line(loading < CLASH_MM3, "bolts load into the door from inside")

    for name, (parts, length, slack) in CABLES.items():
        used = sum(own[p].metadata["length"] for p in parts)
        report.line(length - used >= slack, f"{name}: uses {used} of {length} mm")

    report.held("door", left_bolt, [0, 1, 0], torso)
    for name in ("legs", "arms", "neck"):
        report.held(name, placed[name], [0, 1.2, 0], door)
    report.held("legs (lifting)", placed["legs"], [0, 0, -1], torso)
    report.held("neck (lifting)", neck, [0, 0, 1], torso)
    report.held("head (lifting)", placed["head_shell"], [0, 0, 1], neck)
    report.held("neck in head", neck_in_head, [0, 1.2, 0], own["head_back"])
    report.held("head back", own["head_back"], [0, 1, 0], own["antenna"])
    report.held("antenna in shell", own["antenna"], [0, 1, 0], shell)
    report.held("ears", own["ears"], [0, 1.2, 0], own["head_back"])
    report.held("screen", own["screen_module"], [0, 0.6, 0], own["screen_cartridge"])
    report.held("screen cartridge", own["screen_cartridge"], [0, 0.8, 0], own["pi_cartridge"])
    report.held("Pi cartridge", own["pi_cartridge"], [0, 0.8, 0], own["head_back"])
    report.held("Pi keeper (dropping)", own["pi_keeper"], [0, 0, -1], shell)
    report.held("speaker", placed["speaker"], [0, 1.6, 0], door)
    left_hand, left_arm = half(placed["hands"], 1), half(placed["arms"], 1)
    report.held("arm (pulling out)", left_arm, [1, 0, 0], torso)
    report.held("hand (inward)", left_hand, [-1, 0, 0], torso)
    report.held("hand (outward)", left_hand, [1, 0, 0], left_arm)


def tipping(placed, ballast):
    total, moment = 0.0, np.zeros(3)
    for name, mesh in placed.items():
        if name in NOT_WEIGHED:
            continue
        grams = {**HARDWARE, **SLICED}[name]
        total += grams
        moment += grams * mesh.center_mass
    moment += ballast * np.array([0, 36, 0])
    total += ballast
    center = moment / total
    push = LEGS + SHOULDER + NECK + SCREEN_Z
    weight = total / 1000 * 9.81
    return total, weight * (HEEL - center[1]) / push, weight * HALF_STANCE / push


def turned(name, mesh):
    """The part the way it prints; each hand lies on its inner face, so both must be apart."""
    if name != "hands":
        mesh = mesh.copy()
        return mesh.apply_transform(transforms.rotation_matrix(math.radians(SPIN[name]), [1, 0, 0]))
    sides = [half(mesh, side) for side in (-1, 1) if (mesh.vertices[:, 0] * side > 0).any()]
    for hand in sides:
        side = np.sign(hand.centroid[0])
        hand.apply_transform(transforms.rotation_matrix(-side * math.pi / 2, [0, 1, 0]))
        hand.apply_translation(-hand.bounds[0])
    sides[-1].apply_translation([(len(sides) - 1) * 40, 0, 0])
    return trimesh.util.concatenate(sides)


def printability(report, parts):
    for name in (*SPIN, "hands"):
        mesh = turned(name, half(parts[name], 1) if name in PAIRS else parts[name])
        height = mesh.triangles_center[:, 2] - mesh.bounds[0][2]
        down = mesh.face_normals[:, 2]
        bed = mesh.area_faces[(down < -0.99) & (height < 0.05)].sum() / 100
        hang = mesh.area_faces[(down < -0.72) & (height > 0.3)].sum() / 100
        size = " x ".join(f"{v:.0f}" for v in mesh.extents)
        good = mesh.is_watertight and mesh.body_count == 1
        report.line(good, f"{name} is one solid: {size} mm")
        print(f"       bed {bed:.1f} cm2, flat undersides {hang:.1f} cm2")


def main():
    report = Report()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        with ThreadPoolExecutor(8) as pool:
            names = BODY + HEAD
            own = dict(zip(names, pool.map(lambda n: export(n, out), names), strict=True))
        for tilt in (5, 10, 15):
            own["neck"] = export("neck", out, tilt)
            placed = place(own, tilt)
            clashes = {}
            for a, b in combinations(placed, 2):
                if any(a in parts and b in parts for parts, _, _ in CABLES.values()):
                    continue
                volume = overlap(placed[a], placed[b])
                if volume > SNUG.get(frozenset((a, b)), CLASH_MM3):
                    clashes[a, b] = round(float(volume), 1)
            print(f"tilt {tilt}")
            report.line(not clashes, f"nothing collides {clashes or ''}")
            if tilt == 10:
                check_assembly(report, own, placed, tilt)
                for ballast in (0, 370):
                    total, back, side = tipping(placed, ballast)
                    print(
                        f"  {total:.0f} g with {ballast} g ballast: "
                        f"tips at {back:.1f} N back, {side:.1f} N sideways"
                    )
                printability(report, own)
    if report.failures:
        sys.exit(f"{report.failures} checks failed")


if __name__ == "__main__":
    main()
