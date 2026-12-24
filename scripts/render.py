"""Orthographic z-buffer renderer. render(mesh, colors|None, yaw, pitch) -> HxWx3 uint8. Y up, front = +Z."""
import numpy as np


def raster(v, f, size, scale, center):
    """Return face-id buffer and depth, by point-splatting subdivided triangles via scanline barycentrics."""
    p = (v - center) * scale
    px = p[:, 0] + size[1] / 2
    py = size[0] / 2 - p[:, 1]
    z = p[:, 2]
    zb = np.full(size, -np.inf)
    ib = np.full(size, -1, np.int64)
    tx, ty, tz = px[f], py[f], z[f]
    x0 = np.clip(np.ceil(tx.min(1) - 0.5).astype(int), 0, size[1] - 1)
    x1 = np.clip(np.floor(tx.max(1) - 0.5).astype(int), -1, size[1] - 1)
    y0 = np.clip(np.ceil(ty.min(1) - 0.5).astype(int), 0, size[0] - 1)
    y1 = np.clip(np.floor(ty.max(1) - 0.5).astype(int), -1, size[0] - 1)
    w, h = x1 - x0 + 1, y1 - y0 + 1
    den = (ty[:, 1] - ty[:, 2]) * (tx[:, 0] - tx[:, 2]) + (tx[:, 2] - tx[:, 1]) * (ty[:, 0] - ty[:, 2])
    ok = (w > 0) & (h > 0) & (np.abs(den) > 1e-12)
    ids = np.where(ok)[0]
    n = w[ids] * h[ids]
    # batch so memory stays bounded
    order = np.argsort(n)
    ids, n = ids[order], n[order]
    splits = np.searchsorted(np.cumsum(n), np.arange(4_000_000, n.sum() + 4_000_000, 4_000_000))
    for chunk in np.split(ids, np.unique(splits[splits < len(ids)])):
        if not len(chunk):
            continue
        c = w[chunk] * h[chunk]
        fi = np.repeat(chunk, c)
        k = np.arange(c.sum()) - np.repeat(np.cumsum(c) - c, c)
        gx = x0[fi] + k % w[fi]
        gy = y0[fi] + k // w[fi]
        X, Y = gx + 0.5, gy + 0.5
        a = ((ty[fi, 1] - ty[fi, 2]) * (X - tx[fi, 2]) + (tx[fi, 2] - tx[fi, 1]) * (Y - ty[fi, 2])) / den[fi]
        b = ((ty[fi, 2] - ty[fi, 0]) * (X - tx[fi, 2]) + (tx[fi, 0] - tx[fi, 2]) * (Y - ty[fi, 2])) / den[fi]
        g = 1 - a - b
        ins = (a >= -1e-6) & (b >= -1e-6) & (g >= -1e-6)
        fi, gx, gy = fi[ins], gx[ins], gy[ins]
        d = a[ins] * tz[fi, 0] + b[ins] * tz[fi, 1] + g[ins] * tz[fi, 2]
        o = np.argsort(d)
        fi, gx, gy, d = fi[o], gx[o], gy[o], d[o]
        # last write wins = nearest within the batch
        t_i = np.full(size, -1, np.int64)
        t_z = np.full(size, -np.inf)
        t_i[gy, gx], t_z[gy, gx] = fi, d
        m = t_z > zb
        zb[m], ib[m] = t_z[m], t_i[m]
    return ib, zb


def rot(yaw, pitch=0):
    y, p = np.radians(yaw), np.radians(pitch)
    Ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    Rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return Rx @ Ry


def render(v, f, fcol=None, yaw=0, pitch=0, size=(900, 700), flat=0.0, margin=0.92):
    v = np.asarray(v, float) @ rot(yaw, pitch).T
    lo, hi = v.min(0), v.max(0)
    s = margin * min(size[1] / (hi[0] - lo[0]), size[0] / (hi[1] - lo[1]))
    ib, _ = raster(v, f, size, s, (lo + hi) / 2)
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    L = np.array([-0.35, 0.5, 0.8]); L /= np.linalg.norm(L)
    sh = 0.35 + 0.65 * np.clip(n @ L, 0, 1)
    sh = flat + (1 - flat) * sh
    base = np.full((len(f), 3), 200.0) if fcol is None else np.asarray(fcol, float)
    out = np.full((*size, 3), 235.0)
    m = ib >= 0
    out[m] = base[ib[m]] * sh[ib[m], None]
    return np.clip(out, 0, 255).astype(np.uint8)


if __name__ == "__main__":
    import sys
    import trimesh
    from PIL import Image
    out = sys.argv[1]
    rows = []
    for p in sys.argv[2:]:
        m = trimesh.load(p, process=False)
        rows.append(np.hstack([render(m.vertices, m.faces, None, y) for y in (0, 45, 90, 180)]))
    Image.fromarray(np.vstack(rows)).save(out)
    print(out)
