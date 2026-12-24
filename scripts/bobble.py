"""Mesh, colour and print stages for a two-part bobblehead.

  python bobble.py init   <project>
  python bobble.py crop   <project> <photo> X0 Y0 X1 Y1  FX0 FY0 FX1 FY1    (person box, then face box)
  python bobble.py prep   <project>     raw/{head,body}.ply -> prep/*.npz + guide renders
  python bobble.py check  <project>     do the painted views line up with the guides?
  python bobble.py build  <project>     spring joint, alignment, colours -> final/*.npz + previews
  python bobble.py export <project>     colour 3MF, STLs, preview -> deliver/
  python bobble.py slice  <project>     real slice in OrcaSlicer: time, filament, colour changes

Internal axes: millimetres, Y up, face towards +Z. Exports are Z up.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render import raster, render, rot  # noqa: E402

VIEWS = {"front": 0, "right": 90, "back": 180, "left": -90}
SIZE = {"head": (1024, 1024), "body": (1536, 1024)}      # rows, cols
FACES = {"head": 450_000, "body": 400_000}
BG = (214, 219, 226)
ORCA = os.environ.get("ORCA", "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer")
PROFILES = os.environ.get("ORCA_PROFILES", "/Applications/OrcaSlicer.app/Contents/Resources/profiles")


def load_cfg():
    return json.load(open("config.json"))


# ---------------------------------------------------------------- mesh helpers
def to_man(v, f):
    import manifold3d as m3
    m = m3.Mesh(np.asarray(v, np.float32), np.asarray(f, np.uint32))
    m.merge()
    return m3.Manifold(m)


def from_man(m):
    o = m.to_mesh()
    return np.asarray(o.vert_properties)[:, :3].astype(float), np.asarray(o.tri_verts).astype(np.int64)


def cyl(r, y0, y1, x, z):
    import manifold3d as m3
    return m3.Manifold.cylinder(y1 - y0, r, r, 96).rotate((-90, 0, 0)).translate((x, y0, z))


def face_area(v, f):
    return np.linalg.norm(np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]]), axis=1) / 2


def adjacency(f):
    e = np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), 1)
    t = np.tile(np.arange(len(f)), 3)
    o = np.lexsort((e[:, 1], e[:, 0]))
    e, t = e[o], t[o]
    s = (e[1:] == e[:-1]).all(1)
    return t[:-1][s], t[1:][s]


def refine(v, f, sel):
    """Split selected faces 1->4; neighbours are split to match, so the mesh stays watertight."""
    e = np.sort(np.stack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]], 1), 2)
    u, inv = np.unique(e.reshape(-1, 2), axis=0, return_inverse=True)
    inv = inv.reshape(-1, 3)
    mark = np.zeros(len(u), bool)
    mark[inv[sel].ravel()] = True
    mid = np.full(len(u), -1)
    mid[mark] = len(v) + np.arange(mark.sum())
    v = np.vstack([v, (v[u[mark, 0]] + v[u[mark, 1]]) / 2])
    m = mid[inv]
    k = (m >= 0).sum(1)
    out = [f[k == 0]]
    a, b, c = f[k == 3].T
    x, y, z = m[k == 3].T
    out += [np.c_[a, x, z], np.c_[x, b, y], np.c_[z, y, c], np.c_[x, y, z]]
    for r in range(3):
        F, M = np.roll(f, -r, 1), np.roll(m, -r, 1)
        q = (k == 1) & (M[:, 0] >= 0)
        a, b, c = F[q].T
        x = M[q, 0]
        out += [np.c_[a, x, c], np.c_[x, b, c]]
        q = (k == 2) & (M[:, 2] < 0)
        a, b, c = F[q].T
        x, y = M[q, 0], M[q, 1]
        out += [np.c_[x, b, y], np.c_[a, x, y], np.c_[a, y, c]]
    return v, np.vstack(out)


def edge_report(v, f):
    e = np.sort(np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), 1)
    u, c = np.unique(e, axis=0, return_counts=True)
    return u[c != 2]


def weld(v, f, col):
    """Merge on the grid the files use and drop collapsed or doubled faces."""
    q, inv = np.unique(np.round(v, 4).astype(np.float32), axis=0, return_inverse=True)
    f = inv.ravel()[f]
    k = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    f, col = f[k], col[k]
    _, ix, n = np.unique(np.sort(f, 1), axis=0, return_inverse=True, return_counts=True)
    k = n[ix.ravel()] == 1
    return q.astype(float), f[k], col[k]


def split_bad_edges(v, f, col):
    """Edges shared by 4 faces make slicers complain: give each fan around them its own vertex."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    bad = {tuple(x) for x in edge_report(v, f).tolist()}
    if not bad:
        return v, f, col
    v, f = v.copy(), f.copy()
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    for vid in sorted({x for b in bad for x in b}):
        fs = np.where((f == vid).any(1))[0]
        r, c = [], []
        for a in range(len(fs)):
            for b in range(a + 1, len(fs)):
                sh = (set(f[fs[a]].tolist()) & set(f[fs[b]].tolist())) - {vid}
                if any(tuple(sorted((vid, x))) not in bad for x in sh):
                    r.append(a)
                    c.append(b)
        k, lb = connected_components(coo_matrix((np.ones(len(r)), (r, c)), (len(fs),) * 2), directed=False)
        for q in range(1, k):
            g = fs[lb == q]
            d = n[g].sum(0)
            v = np.vstack([v, v[vid] - 0.002 * d / (np.linalg.norm(d) + 1e-12)])
            f[g] = np.where(f[g] == vid, len(v) - 1, f[g])
    return v, f, col


# ---------------------------------------------------------------- prep
def guide(v, f, yaw, size, path):
    r = rot(yaw)
    p = v @ r.T
    lo, hi = p.min(0), p.max(0)
    s = 0.86 * min(size[1] / (hi[0] - lo[0]), size[0] / (hi[1] - lo[1]))
    c = (lo + hi) / 2
    ib, _ = raster(p, f, size, s, c)
    n = np.cross(p[f[:, 1]] - p[f[:, 0]], p[f[:, 2]] - p[f[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    light = np.array([-0.3, 0.5, 0.8]) / np.linalg.norm([-0.3, 0.5, 0.8])
    out = np.full((*size, 3), BG, np.uint8)
    m = ib >= 0
    out[m] = (60 + 170 * np.clip(n @ light, 0, 1))[ib[m], None].astype(np.uint8)
    Image.fromarray(out).save(path)
    return dict(yaw=yaw, scale=float(s), center=c.tolist())


def prep():
    import fast_simplification
    import manifold3d as m3
    import trimesh
    cfg = load_cfg()
    os.makedirs("prep", exist_ok=True)
    for part in ("head", "body"):
        m = trimesh.load(f"raw/{part}.ply")
        m = max(m.split(only_watertight=False), key=lambda x: len(x.faces))
        trimesh.smoothing.filter_taubin(m, lamb=0.5, nu=0.53, iterations=6)
        v, f = np.asarray(m.vertices, np.float32), np.asarray(m.faces, np.int32)
        if len(f) > FACES[part]:
            v, f = fast_simplification.simplify(v, f, target_count=FACES[part], agg=3)
        v = v * (cfg["height_mm"][part] / float(np.ptp(v[:, 1])))
        man = to_man(v, f)
        if man.status() != m3.Error.NoError or man.num_tri() == 0:
            raise SystemExit(f"{part}: not a solid ({man.status()}). Regenerate the shape with another --seed.")
        parts = man.decompose()
        man = max(parts, key=lambda q: abs(q.volume()))
        v, f = from_man(man)
        if man.volume() < 0:
            f = f[:, ::-1]
        v -= [(v[:, 0].min() + v[:, 0].max()) / 2, v[:, 1].min(), 0]
        views = {k: guide(v, f, y, SIZE[part], f"prep/{part}_guide_{k}.png") for k, y in VIEWS.items()}
        np.savez(f"prep/{part}.npz", v=v, f=f, views=json.dumps(views))
        print(part, "solid ok |", len(f), "faces |", round(abs(man.volume()) / 1000, 1), "cm3 | size mm", np.ptp(v, axis=0).round(1))


def check():
    from scipy import ndimage
    bad = 0
    for part in ("head", "body"):
        row = []
        for view in VIEWS:
            g = np.asarray(Image.open(f"prep/{part}_guide_{view}.png").convert("RGB")).astype(float)
            p = f"prep/{part}_paint_{view}.png"
            if not os.path.exists(p):
                print(part, view, "MISSING", p)
                bad += 1
                continue
            im = Image.open(p).convert("RGB").resize((g.shape[1], g.shape[0]))
            a = np.asarray(im).astype(float)
            mg = np.abs(g - BG).sum(2) > 4
            edge = np.concatenate([a[:10].reshape(-1, 3), a[-10:].reshape(-1, 3), a[:, :10].reshape(-1, 3), a[:, -10:].reshape(-1, 3)])
            bg = np.median(edge, 0)
            noise = np.percentile(np.linalg.norm(edge - bg, axis=1), 99.5)      # low threshold, so white shoes or hair still count
            ma = ndimage.binary_opening(np.linalg.norm(a - bg, axis=2) > max(7, noise + 3), iterations=2)
            lb, n = ndimage.label(~ma)                                          # fill specks, keep real gaps such as between the legs
            ma |= (np.bincount(lb.ravel(), minlength=n + 1) < 1500)[lb]
            iou = (ma & mg).sum() / (ma | mg).sum()
            bad += iou < 0.97
            print(part, view, "overlap", round(float(iou), 3), "OK" if iou >= 0.97 else "REPAINT THIS VIEW")
            row.append(np.asarray(im.resize((512, 512 * g.shape[0] // g.shape[1]))))
        if len(row) == 4:
            Image.fromarray(np.hstack(row)).save(f"prep/{part}_sheet.png")
    if bad:
        raise SystemExit(f"{bad} view(s) need attention")


# ---------------------------------------------------------------- colour
def pixel_mask(s, lab, raw):
    """Shape -> pixel mask. box [x0,y0,x1,y1], ellipse [cx,cy,rx,ry], polygon [[x,y],...], flood [x,y] (+tol)."""
    from scipy import ndimage
    h, w = lab.shape[:2]
    yy, xx = np.mgrid[:h, :w]
    if "box" in s:
        x0, y0, x1, y1 = s["box"]
        return (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
    if "ellipse" in s:
        x, y, rx, ry = s["ellipse"]
        return ((xx - x) / rx) ** 2 + ((yy - y) / ry) ** 2 < 1
    if "polygon" in s:
        from PIL import ImageDraw
        im = Image.new("L", (w, h))
        ImageDraw.Draw(im).polygon([tuple(p) for p in s["polygon"]], fill=1)
        return np.asarray(im) > 0
    x, y = s["flood"]
    seed = np.median(raw[y - 6:y + 7, x - 6:x + 7].reshape(-1, 3), 0)
    m = ndimage.binary_opening(np.linalg.norm(raw - seed, axis=2) < s.get("tol", 11), iterations=4)
    lb, _ = ndimage.label(m)
    if lb[y, x] == 0:
        raise SystemExit(f"flood seed {x},{y} is not on a flat area; move it or raise tol")
    return ndimage.binary_fill_holes(ndimage.binary_closing(lb == lb[y, x], iterations=8))


def label_view(pc, names, view, a, g):
    """Per-pixel region ids for one painted view, plus masks that must be re-applied after smoothing."""
    from scipy import ndimage
    from skimage.color import rgb2lab
    raw = rgb2lab(a)
    lab = ndimage.gaussian_filter(raw, (1.5, 1.5, 0))
    h, w = lab.shape[:2]
    y = np.repeat(((h / 2 - (np.arange(h) + .5)) / g["scale"] + g["center"][1])[:, None], w, 1)
    best, out = np.full((h, w), np.inf), np.zeros((h, w), int)
    for k, r in enumerate(pc["regions"]):
        if view not in r.get("views", VIEWS):
            continue
        m = np.ones((h, w), bool)
        if "y" in r:
            m &= (y >= r["y"][0]) & (y < r["y"][1])
        if "boxes" in r:
            b = np.zeros((h, w), bool)
            for x0, y0, x1, y1 in r["boxes"].get(view, []):
                b[y0:y1, x0:x1] = True
            m &= b
        for s in r.get("samples", []):
            d = np.linalg.norm((lab - rgb2lab(np.array(s, float)[None, None] / 255)) * (.6, 1, 1), axis=2)
            u = m & (d < best)
            best[u], out[u] = d[u], k
    final = []
    for s in pc.get("shapes", []):
        if s["view"] != view:
            continue
        m = pixel_mask(s, lab, raw)
        only = [names.index(x) for x in s["only"]] if "only" in s else None
        out[m if only is None else m & np.isin(out, only)] = names.index(s["region"])
        if s.get("final"):
            final.append((m, only, names.index(s["region"])))
    if view == "front" and pc.get("eyes"):
        e = pc["eyes"]
        yy, xx = np.mgrid[:h, :w]
        for x, y0 in e["centers"]:
            op = ((xx - x) / e["half"][0]) ** 2 + ((yy - y0) / e["half"][1]) ** 2 < 1
            r = np.hypot(xx - x, yy - y0)
            for m, n in ((op, "eye white"), (op & (r < e["iris"]), "iris"), (op & (r < e["pupil"]), "pupil")):
                out[m] = names.index(n)
                final.append((m, None, names.index(n)))
    return out, final


def clean(col, f, area, i, j, rounds, min_area, nlab, fill):
    """Fill unseen faces from neighbours, smooth borders, dissolve islands too small to print."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = len(f)
    A = coo_matrix((np.ones(2 * len(i)), (np.r_[i, j], np.r_[j, i])), (n, n)).tocsr()
    unk = col < 0
    while unk.any():
        oh = np.zeros((n, nlab))
        oh[~unk, col[~unk]] = 1
        s = A @ oh
        hit = unk & (s.sum(1) > 0)
        if not hit.any():
            col[unk] = fill
            break
        col[hit] = s[hit].argmax(1)
        unk = col < 0
    for _ in range(rounds):
        oh = np.zeros((n, nlab))
        oh[np.arange(n), col] = area
        col = (A @ oh + 0.9 * oh).argmax(1)
    for _ in range(4):
        same = col[i] == col[j]
        _, lb = connected_components(coo_matrix((np.ones(same.sum()), (i[same], j[same])), (n, n)), directed=False)
        small = np.bincount(lb, area)[lb] < min_area
        p, q = small[i] & ~same, small[j] & ~same
        key = np.r_[lb[i[p]], lb[j[q]]]
        if not len(key):
            break
        M = coo_matrix((np.ones(len(key)), (key, np.r_[col[j[p]], col[i[q]]])), (lb.max() + 1, nlab)).toarray()
        ch = small & (M.sum(1) > 0)[lb]
        col[ch] = M.argmax(1)[lb[ch]]
    return col


def pattern(p, cen, idx):
    """Clean procedural fabric; projected plaid or stripes turn into blotches at print scale."""
    if p["type"] == "stripes":
        k = np.floor(cen[:, 1] / p["size_mm"]).astype(int) % len(p["colors"])
        return np.array([idx[c] for c in p["colors"]])[k]
    lo, hi = cen.min(0), cen.max(0)
    ax, az = (hi[0] - lo[0]) / 2, (hi[2] - lo[2]) / 2
    cx, cz = (hi[0] + lo[0]) / 2, (hi[2] + lo[2]) / 2
    t = np.linspace(-np.pi, np.pi, 4001)
    s = np.r_[0, np.cumsum(np.hypot(ax * np.cos(t), az * np.sin(t))[1:] * np.diff(t))]
    P = s[-1] / max(3, round(s[-1] / p["size_mm"]))      # whole repeats, so no seam at the back
    pu = (np.interp(np.arctan2((cen[:, 0] - cx) / ax, (cen[:, 2] - cz) / az), t, s) + .3 * P) % P
    pv = cen[:, 1] % P
    bu, bv, w = pu < .42 * P, pv < .42 * P, p.get("line_mm", 1.0) / 2
    c = np.where(bu & bv, idx[p["cross"]], np.where(bu | bv, idx[p["band"]], idx[p["ground"]]))
    c[(abs(pu - .71 * P) < w) | (abs(pv - .71 * P) < w)] = idx[p["line"]]
    return c


def colour(part, cfg, v, f, views, pocket):
    """Region label per face from the painted views, then palette index per face."""
    pc = cfg[part]
    names = [r["name"] for r in pc["regions"]]
    idx = {p["name"]: k for k, p in enumerate(cfg["palette"])}
    joint = names.index("skin")
    if pc.get("eyes"):
        g, e = views["front"], pc["eyes"]
        xs, ys = [c[0] for c in e["centers"]], [c[1] for c in e["centers"]]
        for _ in range(2):
            q = v[f].mean(1)
            px = (q[:, 0] - g["center"][0]) * g["scale"] + SIZE[part][1] / 2
            py = SIZE[part][0] / 2 - (q[:, 1] - g["center"][1]) * g["scale"]
            v, f = refine(v, f, (q[:, 2] > g["center"][2]) & (px > min(xs) - e["half"][0] - 35) & (px < max(xs) + e["half"][0] + 35)
                          & (py > min(ys) - 95) & (py < max(ys) + e["half"][1] + 10))
    cen, area = v[f].mean(1), face_area(v, f)
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    votes, finals, size = np.zeros((len(f), len(names))), [], SIZE[part]
    for view, g in views.items():
        c = np.array(g["center"])
        a = np.asarray(Image.open(f"prep/{part}_paint_{view}.png").convert("RGB").resize((size[1], size[0])))
        lab, fin = label_view(pc, names, view, a, g)
        R = rot(g["yaw"])
        _, zb = raster(v @ R.T, f, size, g["scale"], c)
        q = (cen @ R.T - c) * g["scale"]
        ix = np.clip((q[:, 0] + size[1] / 2).astype(int), 0, size[1] - 1)
        iy = np.clip((size[0] / 2 - q[:, 1]).astype(int), 0, size[0] - 1)
        nz = (n @ R.T)[:, 2]
        vis = (nz > 0.12) & (q[:, 2] > zb[iy, ix] - 0.35 * g["scale"])
        w = 3.0 if (part, view) == ("head", "front") else 1.0
        votes[np.arange(len(f)), lab[iy, ix]] += np.where(vis, nz ** 4, 0) * w
        near = (nz > -0.2) & (q[:, 2] > zb[iy, ix] - 1.0 * g["scale"])
        finals += [(near & m[iy, ix], only, k) for m, only, k in fin]
    lab = np.where(votes.sum(1) > 0, votes.argmax(1), -1)
    lab[pocket(cen)] = joint
    i, j = adjacency(f)
    lab = clean(lab, f, area, i, j, 6, pc.get("min_area", 4.0 if part == "head" else 2.5), len(names), joint)
    for m, only, k in finals:
        lab[m if only is None else m & np.isin(lab, only)] = k
    col = np.array([idx[r["color"]] for r in pc["regions"]])[lab]
    fancy = False
    for k, r in enumerate(pc["regions"]):
        if "pattern" in r and (lab == k).any():
            col[lab == k] = pattern(r["pattern"], cen[lab == k], idx)
            fancy = True
    if fancy:
        col = clean(col, f, area, i, j, 1, 0.5, len(idx), idx["skin"] if "skin" in idx else 0)
    for a_, b_ in cfg.get("merge", {}).items():
        col[col == idx[a_]] = idx[b_]
    tot = area.sum()
    print(part, "colours, % of surface:", {p["name"]: round(float(100 * area[col == k].sum() / tot), 1)
                                          for k, p in enumerate(cfg["palette"]) if (col == k).any()})
    return v, f, col


def build():
    import trimesh
    cfg = load_cfg()
    s = cfg["spring"]
    grip, clear = s["diameter_mm"] / 2 + 0.2, s["diameter_mm"] / 2 + 2.5
    os.makedirs("final", exist_ok=True)
    D = {}
    for part in ("head", "body"):
        d = np.load(f"prep/{part}.npz")
        D[part] = (d["v"], d["f"], json.loads(str(d["views"])))
    (hv, hf, hviews), (bv, bf, bviews) = D["head"], D["body"]
    top = bv[bv[:, 1] > bv[:, 1].max() - 0.8]
    nx, nz = (top[:, [0, 2]].min(0) + top[:, [0, 2]].max(0)) / 2
    stub_r = np.ptp(top[:, [0, 2]], axis=0).min() / 2
    if stub_r < grip + 1.2:
        raise SystemExit(f"neck stub radius {stub_r:.1f} mm is too thin for a {s['diameter_mm']} mm spring; use a thinner spring or a bigger body")
    if s["head_clear_mm"] + s["head_grip_mm"] > 0.45 * np.ptp(hv[:, 1]):
        raise SystemExit("spring pocket is too deep for this head; shorten head_clear_mm / head_grip_mm")
    ntop = float(np.median(top[:, 1])) - 0.4
    com = np.array(trimesh.Trimesh(hv, hf, process=False).center_mass)
    bm = to_man(bv, bf) - cyl(stub_r * 1.8, ntop, ntop + 5, nx, nz) - cyl(grip, ntop - s["body_depth_mm"], ntop + 1, nx, nz)
    near = hv[np.hypot(hv[:, 0] - com[0], hv[:, 2] - com[2]) < clear]
    under = near[near[:, 1] < .25 * np.ptp(hv[:, 1])][:, 1].min()
    roof = under + s["head_clear_mm"]
    hm = to_man(hv, hf) - cyl(clear, under - 5, roof, com[0], com[2]) - cyl(grip, roof - .01, roof + s["head_grip_mm"], com[0], com[2])
    shift = np.array([nx - com[0], ntop + s["gap_mm"] - under, nz - com[2]])
    for _ in range(40):                      # lift until the jaw clears the collar as well as the neck
        gap = hm.translate(tuple(shift)).min_gap(bm, 6.0)
        if gap >= s["gap_mm"] - 0.5:
            break
        shift[1] += 0.5
    print(f"neck axis x={nx:.2f} z={nz:.2f} | head balance point sits on it | clearance {gap:.2f} mm")
    if gap < s["gap_mm"] - 0.5:
        raise SystemExit("head still collides with the body; shrink the head or raise gap_mm")

    def hp(c):
        return (np.hypot(c[:, 0] - com[0], c[:, 2] - com[2]) < clear + .05) & (c[:, 1] < roof + s["head_grip_mm"] + 1)

    def bp(c):
        r = np.hypot(c[:, 0] - nx, c[:, 2] - nz)
        return (r < grip + .05) & (c[:, 1] > ntop - s["body_depth_mm"] - .1) | (r < stub_r + .7) & (c[:, 1] > ntop - 1.5)

    rgb = np.array([p["rgb"] for p in cfg["palette"]])
    R = {}
    for part, man, views, pocket, sh in (("body", bm, bviews, bp, 0), ("head", hm, hviews, hp, shift)):
        v, f, col = colour(part, cfg, *from_man(man), views, pocket)
        R[part] = (v + sh, f, col)
        np.savez(f"final/{part}.npz", v=v + sh, f=f, col=col)
    (bv, bf, bc), (hv, hf, hc) = R["body"], R["head"]
    Image.fromarray(render(hv, hf, rgb[hc], 0, 0, (1200, 1000), flat=.35)).save("final/face.png")
    Image.fromarray(render(bv, bf, rgb[bc], 0, 0, (1300, 850), flat=.35)).save("final/body.png")
    v, f = np.vstack([bv, hv]), np.vstack([bf, hf + len(bv)])
    c = rgb[np.r_[bc, hc]]
    Image.fromarray(np.hstack([render(v, f, c, y, 0, (1300, 620), flat=.35) for y in (0, 45, 90, 180)])).save("final/turnaround.png")


# ---------------------------------------------------------------- export
def zup(v):
    return np.c_[v[:, 0], -v[:, 2], v[:, 1]]


def write_stl(path, v, f, rgb):
    t = v[f].astype("<f4")
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    c = rgb.astype(int) >> 3
    rec = np.zeros(len(f), np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"], rec["v"], rec["a"] = n, t, 0x8000 | (c[:, 0] << 10) | (c[:, 1] << 5) | c[:, 2]
    with open(path, "wb") as h:
        h.write(b"bobblehead, mm, Z up, VisCAM face colour".ljust(80))
        h.write(np.uint32(len(f)).tobytes())
        h.write(rec.tobytes())


def profile(vendor, kind, name):
    """Flatten an OrcaSlicer system profile through its inherits chain."""
    hits = (glob.glob(f"{PROFILES}/{vendor}/{kind}/**/{glob.escape(name)}.json", recursive=True)
            or glob.glob(f"{PROFILES}/OrcaFilamentLibrary/{kind}/**/{glob.escape(name)}.json", recursive=True))
    if not hits:
        raise SystemExit(f"no OrcaSlicer {kind} profile named '{name}' for {vendor} under {PROFILES}")
    d = json.load(open(hits[0]))
    parent = d.pop("inherits", None)
    return {**(profile(vendor, kind, parent) if parent else {}), **d}


def export():
    import trimesh
    cfg = load_cfg()
    name = cfg["name"]
    os.makedirs("deliver", exist_ok=True)
    rgb = np.array([p["rgb"] for p in cfg["palette"]])
    parts = {}
    for p in ("body", "head"):
        d = np.load(f"final/{p}.npz")
        parts[p] = weld(*split_bad_edges(*weld(zup(d["v"]), d["f"], d["col"])))
        left = len(edge_report(*parts[p][:2]))
        if left:
            raise SystemExit(f"{p}: {left} non-manifold edges remain")
    used = sorted(set(np.concatenate([x[2] for x in parts.values()]).tolist()))
    if len(used) > 16:
        raise SystemExit("more than 16 colours; use merge in config.json")
    slot = {c: k + 1 for k, c in enumerate(used)}
    code = {c: ("4", "8")[k - 1] if k < 3 else f"{k - 3:X}C" for c, k in slot.items()}   # Orca/Bambu face paint
    b, h = parts["body"], parts["head"]
    write_stl(f"deliver/{name}_assembled_color.stl", np.vstack([b[0], h[0]]), np.vstack([b[1], h[1] + len(b[0])]), rgb[np.r_[b[2], h[2]]])

    pr = cfg["printer"]
    mac, pro, fil = (profile(pr["vendor"], k, pr[k]) for k in ("machine", "process", "filament"))
    bed = np.array([[float(q) for q in c.split("x")] for c in mac["printable_area"]])
    cx, cy = (bed.min(0) + bed.max(0)) / 2
    wb, wh = np.ptp(b[0][:, 0]), np.ptp(h[0][:, 0])
    left = cx - (wb + 24 + wh) / 2
    place = {"body": left + wb / 2, "head": left + wb + 24 + wh / 2}
    objs, items, conf = [], [], []
    for k, (p, (v, f, col)) in enumerate(parts.items(), 1):
        v = v - [*(v[:, :2].min(0) + v[:, :2].max(0)) / 2, v[:, 2].min()]
        write_stl(f"deliver/{name}_{p}.stl", v, f, rgb[col])
        vs = "".join('<vertex x="%.4f" y="%.4f" z="%.4f"/>' % tuple(q) for q in v)
        ts = "".join(f'<triangle v1="{x}" v2="{y}" v3="{z}" paint_color="{code[c]}"/>' for (x, y, z), c in zip(f.tolist(), col.tolist()))
        main = slot[int(np.bincount(col).argmax())]
        objs.append(f'<object id="{k}" type="model"><mesh><vertices>{vs}</vertices><triangles>{ts}</triangles></mesh></object>')
        items.append(f'<item objectid="{k}" transform="1 0 0 0 1 0 0 0 1 {place[p]:.2f} {cy:.2f} 0" printable="1"/>')
        conf.append(f'<object id="{k}"><metadata key="name" value="{p}"/><metadata key="extruder" value="{main}"/>'
                    f'<part id="{k}" subtype="normal_part"><metadata key="name" value="{p}"/></part></object>')
    x = '<?xml version="1.0" encoding="UTF-8"?>'
    model = (x + '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021"><metadata name="Application">BambuStudio-02.03.00.00</metadata>'
             f'<metadata name="BambuStudio:3mfVersion">1</metadata><resources>{"".join(objs)}</resources><build>{"".join(items)}</build></model>')
    n = len(used)
    skip = {"type", "from", "name", "instantiation", "setting_id", "filament_id", "compatible_printers", "compatible_prints", "inherits", "description"}
    fil.setdefault("filament_is_support", ["0"])
    fil.setdefault("filament_soluble", ["0"])
    pro.update(enable_support="1", support_type="tree(auto)", enable_prime_tower="1" if n > 1 else "0")
    proj = {k: v for d in (mac, pro) for k, v in d.items() if k not in skip}
    proj.update({k: (v * n if isinstance(v, list) and len(v) == 1 else v) for k, v in fil.items() if k not in skip})
    proj.update({"name": "project_settings", "from": "project", "version": "2.3.2.0", "printer_settings_id": mac["name"], "print_settings_id": pro["name"],
                 "filament_settings_id": [fil["name"]] * n, "filament_colour": ["#%02X%02X%02X" % tuple(rgb[c]) for c in used]})
    ns, ct = "http://schemas.openxmlformats.org/package/2006/", "application/vnd."
    with zipfile.ZipFile(f"deliver/{name}_color.3mf", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("[Content_Types].xml", f'{x}<Types xmlns="{ns}content-types"><Default Extension="rels" ContentType="{ct}openxmlformats-package.relationships+xml"/>'
                                          f'<Default Extension="model" ContentType="{ct}ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", f'{x}<Relationships xmlns="{ns}relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" '
                                  'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", f'{x}<config>{"".join(conf)}</config>')
        z.writestr("Metadata/project_settings.config", json.dumps(proj, indent=1))

    # read the finished file back; never preview working data
    raw = open(f"deliver/{name}_assembled_color.stl", "rb").read()
    r = np.frombuffer(raw[84:], np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    a = r["a"].astype(int)
    c = np.c_[(a >> 10) & 31, (a >> 5) & 31, a & 31] * 8 + 4
    v = r["v"].reshape(-1, 3).astype(float)
    v = np.c_[v[:, 0], v[:, 2], -v[:, 1]]
    f = np.arange(len(v)).reshape(-1, 3)
    Image.fromarray(np.hstack([render(v, f, c, y, 0, (1300, 620), flat=.35) for y in (0, 45, 90, 180)])).save("deliver/preview.png")
    print("filament slots:", {slot[k]: cfg["palette"][k]["name"] for k in used})
    ok = True
    for p in sorted(glob.glob("deliver/*")):
        line = f"{os.path.basename(p)} {os.path.getsize(p) / 1e6:.1f} MB"
        if p.endswith(".stl"):
            m = trimesh.load(p)
            ok &= m.is_watertight
            line += f" | watertight {m.is_watertight} | bodies {m.body_count} | size mm {m.extents.round(1)} | {m.volume / 1000:.1f} cm3"
        print(line)
    if not ok:
        raise SystemExit("an STL is not watertight; do not deliver")


def slice_():
    if not os.path.exists(ORCA):
        raise SystemExit(f"OrcaSlicer not found at {ORCA}; set ORCA and ORCA_PROFILES")
    name = load_cfg()["name"]
    shutil.rmtree("slice", ignore_errors=True)
    os.makedirs("slice")
    r = subprocess.run([ORCA, "--slice", "0", "--arrange", "0", "--debug", "2", "--outputdir", "slice", f"deliver/{name}_color.3mf"],
                       capture_output=True, text=True, timeout=1500)
    g = glob.glob("slice/*.gcode")
    if not g:
        raise SystemExit("slice failed:\n" + (r.stdout + r.stderr)[-2000:])
    t = open(g[0], errors="ignore").read()
    for k in ("total filament used \\[g\\]", "total filament change", "total layers count", "estimated printing time \\(normal mode\\)"):
        m = re.search(rf"^; ({k}) = (.*)$", t, re.M)
        print(f"{m[1]}: {m[2]}" if m else f"{k}: not reported")


def crop(photo, *b):
    b = [int(x) for x in b]
    im = Image.open(photo).convert("RGB")
    os.makedirs("ref", exist_ok=True)
    im.crop(b[:4]).save("ref/crop.png")
    f = im.crop(b[4:8])
    f.resize((f.width * 1200 // f.height, 1200), Image.LANCZOS).save("ref/face.png")
    print("photo", im.size, "-> ref/crop.png, ref/face.png")


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    stage, proj, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
    if stage == "crop":
        rest[0] = os.path.abspath(rest[0])
    os.makedirs(proj, exist_ok=True)
    os.chdir(proj)
    if stage == "init":
        if os.path.exists("config.json"):
            raise SystemExit("config.json already exists; not overwriting")
        shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "config.json"), "config.json")
        print("edit", os.path.abspath("config.json"))
        return
    {"crop": crop, "prep": prep, "check": check, "build": build, "export": export, "slice": slice_}[stage](*rest)


if __name__ == "__main__":
    main()
