# Settings in config.json

All pixel positions refer to the painted views: `prep/head_paint_<view>.png` (1024 x 1024) and `prep/body_paint_<view>.png` (1024 wide x 1536 high). Views are `front`, `right`, `back`, `left`. Heights (`y`) are millimeters above the bottom of that part.

## palette and merge

`palette` lists the filaments: a name and an RGB color. Up to 16.

`merge` folds colors together without redoing any regions, for printers with fewer slots:

```json
"merge": {"forest green": "navy", "dusty blue": "gray", "cream": "gray", "brown": "black"}
```

## regions

Each painted pixel goes to the region with the closest sample color. List several samples per region (light, middle, dark), because painted views are never perfectly flat. Read them off the images with a color picker or k-means.

- `name`: free text. Both parts need a region called `skin` (used inside the spring joint).
- `color`: a palette name.
- `samples`: list of RGB colors. Leave out for regions that are only drawn by `shapes` or `eyes`.
- `y`: `[low, high]` in mm. Separates trousers from shoes, or hands from the neck.
- `views` and `boxes`: limit a region to some views, or to boxes in a view. Good for brows.
- `pattern`: replaces the region with a clean drawn fabric.

```json
{"type": "plaid", "ground": "forest green", "band": "dusty blue", "cross": "navy", "line": "cream", "size_mm": 10.4, "line_mm": 1.0}
{"type": "stripes", "colors": ["red", "white"], "size_mm": 5}
```

Sample all the colors of the fabric into one region, then add the pattern. Keep lines at 0.8 mm or wider for a 0.4 mm nozzle.

- `min_area` (set on the part, not on a region): patches smaller than this many square mm are dissolved. Default 4 for the head and 2.5 for the body.

## shapes

Drawn corrections, applied in order on one view:

```json
{"view": "front", "box": [270, 600, 755, 960], "region": "skin"}
{"view": "front", "ellipse": [446, 425, 19, 19], "region": "buttons"}
{"view": "front", "polygon": [[412, 204], [608, 204], [606, 745], [452, 745]], "region": "tee"}
{"view": "front", "flood": [520, 500], "tol": 11, "region": "tee"}
```

- `flood` fills the flat area around a point. Best for a T-shirt between two open shirt sides.
- `only`: change just the pixels that currently belong to these regions.
- `final`: apply again after smoothing, so small details survive.

Typical uses: stubble that was matched to gray hair (box over the lower face, region `skin`), shirt buttons (ellipses), gray specks on glasses (box with `only` hair and `final`).

## eyes

Needs regions named `eye white`, `iris` and `pupil`. `centers` are the two eye centers in the front head view, `half` is half the width and height of the eye opening, `iris` and `pupil` are radii in pixels. Remove `eyes` for closed eyes or sunglasses.

## spring

| Setting | Meaning |
|---|---|
| `diameter_mm` | Outside diameter of the spring. Holes are 0.4 mm wider. |
| `length_mm` | For your notes. Should equal body depth + gap + head clearance + head grip. |
| `body_depth_mm` | Hole depth in the neck. |
| `head_clear_mm` | Wide pocket under the head, so the spring can bend. |
| `head_grip_mm` | Narrow hole above it, where the spring is glued. |
| `gap_mm` | Space between the neck and the head. |

The head is placed so that its balance point sits exactly on the neck axis, then raised until it clears the collar. For a fixed head, glue in a rod of the same size instead of a spring.

## printer

Exact OrcaSlicer profile names. Find them as file names under `profiles/<vendor>/{machine,process,filament}` in the OrcaSlicer app.
