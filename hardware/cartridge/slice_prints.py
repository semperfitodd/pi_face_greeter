r"""Slice the seven real prints for the K2 with Creality Print. Run export_prints.py first.

uv run --no-project --with trimesh==5.2.6 --with scipy --with networkx python slice_prints.py
"""

import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from zipfile import ZipFile

import trimesh

PRINTS = Path(__file__).parent / "prints"
APP = Path("/Applications/Creality Print.app/Contents")
PROFILES = APP / "Resources" / "profiles" / "Creality"
NOZZLE = "Creality K2 0.4 nozzle"
BED = 260
PETG, PLA = f"Generic PETG @{NOZZLE}", f"Generic PLA @{NOZZLE}"
# The K2's four bays in order, with the color loaded in each.
BAYS = [(PETG, "#000000"), (PETG, "#694431"), (PLA, "#C3C5C7"), (PETG, "#FFFFFF")]
BLACK, GRAY, WHITE = 1, 3, 4
PROCESS = {
    "wall_loops": "3",
    "enable_support": "0",
    "curr_bed_type": "Textured PEI Plate",
    "wipe_tower_x": ["208"],
    "wipe_tower_y": ["100"],
}
# Crisp color edges: a slow first layer, then a climb to full speed.
SLOW_START = {
    "initial_layer_speed": "30",
    "initial_layer_infill_speed": "50",
    "slow_down_layers": "6",
}
NOT_SETTINGS = {
    *("name", "type", "from", "inherits", "instantiation", "setting_id", "filament_id"),
    *("compatible_printers", "compatible_prints", "compatible_printers_condition"),
}
MUST_MATCH_PROFILE = (
    "nozzle_temperature",
    "nozzle_temperature_initial_layer",
    "textured_plate_temp",
    "textured_plate_temp_initial_layer",
    "filament_max_volumetric_speed",
    "filament_flow_ratio",
    "filament_density",
    "filament_type",
)
FLUSH_TO_WHITE, FLUSH = "600", "280"
# Print: its pieces as (part, bay, corner), where None shares the corner of the piece before it.
PRINTS_IN_ORDER = {
    "1-small-black-parts": [
        ("antenna", BLACK, (0, 0)),
        ("screen_cartridge", BLACK, (32, 0)),
        ("pi_cartridge", BLACK, (32, 92)),
        ("neck", BLACK, (32, 176)),
        ("camera_keeper", BLACK, (135, 176)),
        ("pi_keeper", BLACK, (135, 190)),
        ("hands-0", BLACK, (188, 0)),
        ("hands-1", BLACK, (188, 40)),
    ],
    "2-head-shell": [("head_shell", WHITE, (0, 0)), ("visor", BLACK, None)],
    "3-head-back": [("head_back", BLACK, (0, 0))],
    "4-body": [("torso", WHITE, (0, 0)), ("torso_letters", BLACK, None)],
    "5-body-door": [("body_door", BLACK, (0, 0)), ("door_letters", WHITE, None)],
    "6-legs": [("legs", BLACK, (0, 0))],
    "7-gray-parts": [
        ("arms", GRAY, (0, 0)),
        ("ears", GRAY, (0, 70)),
        ("slide_bolts", GRAY, (0, 115)),
    ],
}


def profile(kind, name):
    data = json.loads((PROFILES / kind / f"{name}.json").read_text())
    parent = profile(kind, data.pop("inherits")) if data.get("inherits") else {}
    return {**parent, **data}


def load(name):
    part, _, piece = name.partition("-")
    mesh = trimesh.load(PRINTS / f"{part}.stl")
    return sorted(mesh.split(), key=lambda m: m.bounds[0][0])[int(piece)] if piece else mesh


def lay_out(pieces):
    """Groups of (name, bay, mesh); an inlay joins its host's group and keeps its place in it."""
    groups, shift = [], None
    for name, bay, corner in pieces:
        mesh = load(name)
        if corner is None:
            groups[-1].append((name, bay, mesh.apply_translation(shift)))
        else:
            shift = [*corner, 0] - mesh.bounds[0]
            groups.append([(name, bay, mesh.apply_translation(shift))])
    low = min(g[0][2].bounds[0][:2].tolist() for g in groups)
    high = [max(g[0][2].bounds[1][axis] for g in groups) for axis in (0, 1)]
    two_colors = len({bay for _, bay, _ in pieces}) > 1
    width = 200 if two_colors else BED  # leaves room for the purge tower
    middle = [(width - high[0] - low[0]) / 2, (BED - high[1] - low[1]) / 2, 0]
    for group in groups:
        for _, _, mesh in group:
            mesh.apply_translation(middle)
            if (mesh.bounds[0][:2] < 3).any() or (mesh.bounds[1][:2] > BED - 3).any():
                sys.exit("a print does not fit the bed")
    for (a, *_), (b, *_) in combinations(groups, 2):
        a, b = a[2].bounds[:, :2], b[2].bounds[:, :2]
        if (a[0] < b[1] + 2).all() and (b[0] < a[1] + 2).all():
            sys.exit("two pieces are too close on the plate")
    return groups


def project_settings(two_colors):
    filaments = [profile("filament", kind) for kind, _ in BAYS]
    settings = {
        **profile("machine", NOZZLE),
        **profile("process", f"0.20mm Standard @{NOZZLE}"),
        **PROCESS,
        **(SLOW_START if two_colors else {}),
    }
    for key in set.intersection(*map(set, filaments)) - NOT_SETTINGS:
        values = [filament[key] for filament in filaments]
        settings[key] = [value[0] if isinstance(value, list) else value for value in values]
    return {
        **settings,
        "name": "project_settings",
        "from": "project",
        "version": "8.0.0.7721",
        "printer_settings_id": NOZZLE,
        "print_settings_id": f"0.20mm Standard @{NOZZLE}",
        "filament_settings_id": [kind for kind, _ in BAYS],
        "filament_colour": [color for _, color in BAYS],
        "flush_volumes_matrix": [
            "0" if a == b else FLUSH_TO_WHITE if b == WHITE - 1 else FLUSH
            for a in range(4)
            for b in range(4)
        ],
    }


def write_project(path, groups, print_settings):
    objects, items, settings, placed, number = [], [], [], [], 0
    for group in groups:
        ids = []
        for name, bay, mesh in group:
            number += 1
            ids.append((number, name, bay))
            points = "".join(
                f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in mesh.vertices
            )
            faces = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in mesh.faces)
            objects.append(
                f'<object id="{number}" type="model"><mesh><vertices>{points}</vertices>'
                f"<triangles>{faces}</triangles></mesh></object>"
            )
        number += 1
        parts = "".join(f'<component objectid="{i}"/>' for i, _, _ in ids)
        objects.append(
            f'<object id="{number}" type="model"><components>{parts}</components></object>'
        )
        items.append(
            f'<item objectid="{number}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>'
        )
        placed.append(
            f'<model_instance><metadata key="object_id" value="{number}"/>'
            f'<metadata key="instance_id" value="0"/>'
            f'<metadata key="identify_id" value="{100 + number}"/></model_instance>'
        )
        rows = "".join(
            f'<part id="{i}" subtype="normal_part"><metadata key="name" value="{name}"/>'
            f'<metadata key="extruder" value="{bay}"/></part>'
            for i, name, bay in ids
        )
        settings.append(
            f'<object id="{number}"><metadata key="name" value="{ids[0][1]}"/>'
            f'<metadata key="extruder" value="{ids[0][2]}"/>{rows}</object>'
        )
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    kind = "http://schemas.openxmlformats.org/package/2006"
    core = "http://schemas.microsoft.com/3dmanufacturing"
    with ZipFile(path, "w") as project:
        project.writestr(
            "[Content_Types].xml",
            f'{head}<Types xmlns="{kind}/content-types"><Default Extension="rels" ContentType='
            '"application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" '
            'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
        )
        project.writestr(
            "_rels/.rels",
            f'{head}<Relationships xmlns="{kind}/relationships"><Relationship Target='
            f'"/3D/3dmodel.model" Id="rel-1" Type="{core}/2013/01/3dmodel"/></Relationships>',
        )
        project.writestr(
            "3D/3dmodel.model",
            f'{head}<model unit="millimeter" xmlns="{core}/core/2015/02">'
            '<metadata name="Application">Creality_Print V8.0.0.7721 Release</metadata>'
            f"<resources>{''.join(objects)}</resources><build>{''.join(items)}</build></model>",
        )
        plate = f'<plate><metadata key="plater_id" value="1"/>{"".join(placed)}</plate>'
        project.writestr(
            "Metadata/model_settings.config", f"{head}<config>{''.join(settings)}{plate}</config>"
        )
        project.writestr("Metadata/project_settings.config", json.dumps(print_settings))


def slice_print(name, pieces, folder):
    folder = folder / name
    folder.mkdir()
    two_colors = len({bay for _, bay, _ in pieces}) > 1
    write_project(folder / "print.3mf", lay_out(pieces), project_settings(two_colors))
    command = [
        *(APP / "MacOS" / "CrealityPrint", "--cli", "--datadir", folder / "data"),
        *("--slice", "0", "--need-gcode-file", "--outputdir", folder, folder / "print.3mf"),
    ]
    done = subprocess.run(command, capture_output=True, text=True, timeout=300)
    gcode = folder / "plate_1.gcode"
    if not gcode.exists():
        sys.exit(f"{name} did not slice:\n{(done.stdout + done.stderr)[-1500:]}")
    text = gcode.read_text()
    check(name, pieces, text)
    (PRINTS / f"{name}.gcode").write_text(text)
    time = re.search(r"estimated printing time \(normal mode\) = (.*)", text)[1]
    grams = re.search(r"; total filament used \[g\] = (.*)", text)[1]
    return f"{name}: {time}, {grams} g, {len(re.findall(r'^T[0-3]', text, re.M))} color loads"


def check(name, pieces, text):
    wanted = {f"T{bay - 1}" for _, bay, _ in pieces}
    if set(re.findall(r"^T\d+", text, re.M)) != wanted:
        sys.exit(f"{name} does not use exactly the bays {sorted(wanted)}")
    used = sorted({bay for _, bay, _ in pieces})
    for key in MUST_MATCH_PROFILE:
        sliced = re.split("[,;]", re.search(rf"^; {key} = (.*)$", text, re.M)[1])
        for bay in used:
            expected = profile("filament", BAYS[bay - 1][0])[key]
            expected = expected[0] if isinstance(expected, list) else expected
            if sliced[bay - 1].strip('"') != expected:
                sys.exit(f"{name}: bay {bay} has {key} {sliced[bay - 1]}, not {expected}")
    moves = re.findall(r"^G1 X([\d.-]+) Y([\d.-]+)[^\n]* E[\d.]", text, re.M)
    if not all(0 < float(v) < BED for move in moves for v in move):
        sys.exit(f"{name} prints outside the bed")


def main():
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(slice_print, n, p, Path(tmp)) for n, p in PRINTS_IN_ORDER.items()]
        for job in jobs:
            print(job.result())


if __name__ == "__main__":
    main()
