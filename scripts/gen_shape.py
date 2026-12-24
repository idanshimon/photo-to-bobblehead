"""python gen_shape.py <project> <head|body> [--octree 384] [--steps 50] [--seed 7]
ref/<part>.png -> raw/<part>.ply. Runs Hunyuan3D-2.1 (shape stage, MLX) locally; nothing is uploaded."""
import argparse
import os
import sys
import time
import types

import numpy as np
from PIL import Image
from scipy import ndimage

ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("part", choices=["head", "body"])
ap.add_argument("--octree", type=int, default=384)
ap.add_argument("--steps", type=int, default=50)
ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args()
ENGINE = os.environ.get("BOBBLE_ENGINE", os.path.expanduser("~/.cache/photo-to-bobblehead"))
os.chdir(a.project)
os.makedirs("raw", exist_ok=True)

im = np.asarray(Image.open(f"ref/{a.part}.png").convert("RGB")).astype(np.float32)
edge = np.concatenate([im[:12].reshape(-1, 3), im[-12:].reshape(-1, 3), im[:, :12].reshape(-1, 3), im[:, -12:].reshape(-1, 3)])
bg = np.median(edge, 0)
near = np.linalg.norm(im - bg, axis=2) < max(22, np.percentile(np.linalg.norm(edge - bg, axis=1), 99) + 10)
lab, _ = ndimage.label(near)
out = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
fg = ndimage.binary_opening(ndimage.binary_fill_holes(~np.isin(lab, out[out > 0])), iterations=2)
lab, n = ndimage.label(fg)
fg = lab == 1 + np.argmax(ndimage.sum(fg, lab, range(1, n + 1)))
ys, xs = np.where(fg)
y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
if min(y0, x0, im.shape[0] - y1, im.shape[1] - x1) < 4:
    print("warning: the subject touches the image border; the shape may be cut off")
side = int(max(y1 - y0, x1 - x0) / 0.85)
al = ndimage.gaussian_filter(fg.astype(np.float32), 0.8)[..., None]
sq = np.full((side, side, 3), 255, np.uint8)
oy, ox = (side - (y1 - y0)) // 2, (side - (x1 - x0)) // 2
sq[oy:oy + y1 - y0, ox:ox + x1 - x0] = (im * al + 255 * (1 - al)).astype(np.uint8)[y0:y1, x0:x1]
inp = f"raw/{a.part}_input.png"
Image.fromarray(sq).save(inp)

# The package __init__ files import torch; register bare packages so only the MLX modules load.
pk = f"{ENGINE}/hy3d/hy3dshape/hy3dshape"
for name, path in (("hy3dshape", pk), ("hy3dshape.models", f"{pk}/models"),
                   ("hy3dshape.models.denoisers", f"{pk}/models/denoisers"),
                   ("hy3dshape.models.autoencoders", f"{pk}/models/autoencoders")):
    m = types.ModuleType(name)
    m.__path__ = [path]
    sys.modules[name] = m
from hy3dshape.pipeline_mlx import ShapePipeline  # noqa: E402

t = time.time()
mesh = ShapePipeline.from_pretrained(f"{ENGINE}/weights")(
    inp, num_inference_steps=a.steps, guidance_scale=5.0, octree_resolution=a.octree, seed=a.seed)
mesh.export(f"raw/{a.part}.ply")
print(a.part, "done in", round(time.time() - t), "s |", len(mesh.faces), "faces | extents", mesh.extents.round(2))
if mesh.extents.min() < 0.25 * mesh.extents.max():
    print("warning: very flat result; try another --seed or a cleaner reference image")
