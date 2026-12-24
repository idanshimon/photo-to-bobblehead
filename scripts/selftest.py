"""python selftest.py [work-dir]   Check the install with a made-up toy figure. No photo, image service or model needed."""
import json
import os
import sys
import tempfile

import numpy as np
import trimesh
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bobble  # noqa: E402
from render import raster, rot  # noqa: E402

work = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="bobble-selftest-"))
os.makedirs(f"{work}/raw", exist_ok=True)
os.chdir(work)


def up(m):                       # trimesh cylinders run along Z; make them run along Y
    m.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
    return m


def at(m, *t):
    m.apply_translation(t)
    return m


head = trimesh.creation.icosphere(subdivisions=6, radius=1)
head.vertices *= [.8, 1, .95]
nose = at(trimesh.creation.icosphere(subdivisions=4, radius=.16), 0, -.05, .95)
trimesh.boolean.union([head, nose], engine="manifold").export("raw/head.ply")
cyl = trimesh.creation.cylinder
body = [at(up(cyl(.6, .1, sections=128)), 0, .05, 0), at(up(cyl(.14, .8, sections=96)), -.18, .45, 0), at(up(cyl(.14, .8, sections=96)), .18, .45, 0),
        at(up(cyl(.38, 1.0, sections=128)), 0, 1.3, 0), at(up(cyl(.15, .25, sections=96)), 0, 1.88, 0)]
b = trimesh.boolean.union(body, engine="manifold")
for _ in range(3):
    b = b.subdivide_to_size(.03) if len(b.faces) < 60000 else b
b.export("raw/body.ply")

pal = {"skin": [222, 165, 125], "gray": [176, 176, 180], "white": [238, 230, 208], "brown": [104, 68, 44], "black": [32, 32, 34],
       "red": [180, 40, 40], "blue": [34, 48, 84]}
cfg = {"name": "selftest", "height_mm": {"head": 62, "body": 90},
       "spring": {"diameter_mm": 8, "length_mm": 35, "body_depth_mm": 12, "head_clear_mm": 13, "head_grip_mm": 7, "gap_mm": 3},
       "printer": json.load(open(f"{HERE}/../templates/config.json"))["printer"],
       "palette": [{"name": k, "rgb": v} for k, v in pal.items()],
       "head": {"regions": [{"name": "skin", "color": "skin", "samples": [pal["skin"]]}, {"name": "hair", "color": "gray", "samples": [pal["gray"]]},
                            {"name": "eye white", "color": "white"}, {"name": "iris", "color": "brown"}, {"name": "pupil", "color": "black"}],
                "eyes": {"centers": [[410, 440], [614, 440]], "half": [44, 17], "iris": 20, "pupil": 11}},
       "body": {"regions": [{"name": "skin", "color": "skin", "samples": [pal["skin"]]}, {"name": "base", "color": "black", "samples": [pal["black"]]},
                            {"name": "legs", "color": "blue", "samples": [pal["blue"]]},
                            {"name": "shirt", "color": "red", "samples": [pal["red"]],
                             "pattern": {"type": "stripes", "colors": ["red", "white"], "size_mm": 5}}]}}
json.dump(cfg, open("config.json", "w"), indent=1)


def truth(part, c):
    if part == "head":
        return np.where((c[:, 1] > 44) | (c[:, 2] < -8) & (c[:, 1] > 15), 1, 0)[:, None]
    y = c[:, 1] / 90 * 2.005
    return np.select([y < .1, y < .8, y < 1.8], [1, 2, 3], 0)[:, None]


print("== prep")
bobble.prep()
for part, cols in (("head", ["skin", "gray"]), ("body", ["skin", "black", "blue", "red"])):
    d = np.load(f"prep/{part}.npz")
    v, f = d["v"], d["f"]
    rgb = np.array([pal[c] for c in cols])[truth(part, v[f].mean(1))[:, 0]]
    for name, g in json.loads(str(d["views"])).items():      # stand-in for the image tool: paint each guide exactly
        ib, _ = raster(v @ rot(g["yaw"]).T, f, bobble.SIZE[part], g["scale"], np.array(g["center"]))
        im = np.full((*bobble.SIZE[part], 3), bobble.BG, np.uint8)
        im[ib >= 0] = rgb[ib[ib >= 0]]
        Image.fromarray(im).save(f"prep/{part}_paint_{name}.png")
print("== check")
bobble.check()
print("== build")
bobble.build()
print("== export")
bobble.export()

h, b = np.load("final/head.npz"), np.load("final/body.npz")
names = list(pal)
d = np.load("prep/head.npz")
shift = h["v"].min(0)[1] - d["v"].min(0)[1]
c = h["v"][h["f"]].mean(1)
area = bobble.face_area(h["v"], h["f"])
c0 = c - [0, shift, 0]
c0[:, 2] -= (h["v"][:, 2].max() - d["v"][:, 2].max())
want = np.array([names.index("skin"), names.index("gray")])[truth("head", c0)[:, 0]]
keep = np.isin(h["col"], [names.index("skin"), names.index("gray")])
good = area[keep & (h["col"] == want)].sum() / area[keep].sum()
A = sorted(trimesh.load("deliver/selftest_assembled_color.stl").split(), key=lambda m: m.bounds[0][2])
top = A[0].vertices[A[0].vertices[:, 2] > A[0].bounds[1][2] - .05]
off = np.abs((top.min(0) + top.max(0))[:2] / 2 - A[1].center_mass[:2]).max()
tests = {"two solid parts": len(A) == 2 and all(m.is_watertight for m in A), "head balanced over neck (<0.3 mm)": off < .3,
         "head clears body": A[1].bounds[0][2] - A[0].bounds[1][2] > 2, "colours land where painted (>95%)": good > .95,
         "eyes and stripes present": set(range(len(names))) == set(np.r_[h["col"], b["col"]].tolist())}
if os.path.exists(bobble.ORCA):
    print("== slice")
    bobble.slice_()
    tests["slices in OrcaSlicer"] = True
else:
    print("OrcaSlicer not installed: slice test skipped")
print(f"\nbalance offset {off:.2f} mm, colour match {good:.1%}, files in {work}")
for k, ok in tests.items():
    print("PASS" if ok else "FAIL", k)
sys.exit(not all(tests.values()))
