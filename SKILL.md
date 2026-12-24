---
name: photo-to-bobblehead
description: Use when making a bobblehead from a photo. Color 3MF + STL.
version: 0.1.0
author: Idan Shimon (idanshimon), Hermes Agent
license: MIT
platforms: [macos]
metadata:
  hermes:
    tags: [3d-printing, bobblehead, figurine, stl, 3mf, photo]
---

# Photo to Bobblehead

Turns one photo of a person into a two-part bobblehead (head and body with a spring joint), painted per face, checked as watertight, and sliced in OrcaSlicer. Output is a color 3MF plus STLs. Shapes are generated on the Mac; only the image steps use an online service. For badges, medals and flat plaques use a relief workflow instead.

## When to Use

- "Make a bobblehead / figurine / mini-me from this photo"
- "Turn this person into a 3D print, with colors"
- Don't use for: flat reliefs, mechanical parts, or a scan-accurate likeness.

## Prerequisites

- Apple Silicon Mac. Tested on an M5 Pro with 64 GB; the model port's README suggests 32 GB or more.
- `uv` and about 8 GB of free disk. OrcaSlicer in `/Applications` (or set `ORCA` and `ORCA_PROFILES`).
- An image-edit service. `scripts/images.py` uses Azure OpenAI through `az login`, with `AOAI_ENDPOINT` and `AOAI_DEPLOYMENTS` set. For any other image tool, run it with `--print` to get the prompts, references and output names.
- The shape model has its own license (Tencent Hunyuan 3D 2.1 Community License). It does not cover use in the EU, UK or South Korea. Read `LICENSE` in the weights folder.

Install once, then run the self-test (no photo needed). `$S` is this skill's folder:

```bash
bash $S/scripts/setup.sh
PY=${BOBBLE_ENGINE:-$HOME/.cache/photo-to-bobblehead}/.venv/bin/python
$PY $S/scripts/selftest.py        # every line must say PASS
```

## Ask first

1. Which printer, and how many colors can it load? This decides the palette.
2. Moving head (spring) or fixed?
3. Tell the user which service the photo goes to before sending it.

## Procedure

Run everything through `terminal`. `P` is a new project folder, one per person.

1. **Start.** `$PY $S/scripts/bobble.py init P`. Look at the photo with `vision_analyze`, then fill in `describe` in `P/config.json`: likeness, outfit, back view and paint colors. Say which parts are invented (legs and shoes are often out of frame).
   Done when: every placeholder under `describe` is replaced.
2. **Crop.** `bobble.py crop P photo.jpg X0 Y0 X1 Y1 FX0 FY0 FX1 FY1` (person box, then face box). Done when: `ref/crop.png` shows the person and as little of anyone else as possible.
3. **Concept.** `images.py concept P`. **Send `ref/concept.png` to the user and wait for an OK on the face.** This is the cheapest place to change anything. To redo it, delete the file and run again.
4. **Split.** `images.py split P` makes the head, the headless body and both back views. Done when: the head has a closed underside and no neck, and the body has a flat-topped neck stub that is its highest point.
5. **Shape.** `gen_shape.py P head`, then `gen_shape.py P body`. About 2 to 2.5 minutes each on the M5 Pro. For a quick look add `--octree 128 --steps 10` (about 30 s). Bad shape: change `--seed`.
6. **Prep.** `bobble.py prep P` cleans the shapes, scales them to millimeters and renders guide views. Done when: both parts say `solid ok`.
7. **Paint.** `images.py paint P`, then `bobble.py check P`. Done when: all 8 views say OK. For a failed view, delete its file and run `images.py paint P head:left`.
8. **Colors.** Set `palette`, `regions`, `eyes` and `shapes` in `config.json` ([color settings](references/config.md), [example with glasses and a plaid shirt](templates/example-plaid-shirt.json), [example with long hair and plain clothes](examples/config.json)), then `bobble.py build P`. Look at `final/face.png`, `final/body.png` and `final/turnaround.png`, including the head from the side. Repeat until clean; one pass takes under 20 s.
9. **Export and slice.** `bobble.py export P`, then `bobble.py slice P`. Done when: every STL says `watertight True` and the slice reports time, filament and color changes.
10. **Deliver.** Send `deliver/preview.png`, the color 3MF and the STLs. Include the spring size and the slicer's numbers.

## What to tell the user

- **Color lives in the 3MF.** Standard STL has no color. The STLs here carry per-face color bits that few programs read.
- **Give the real cost of color.** An 8-color plaid figure 15.5 cm tall on a single-nozzle printer came to about 1,780 filament changes and 51 hours. A 4-color version of it still took 1,212 changes and 41 hours. On one nozzle, recommend printing in one color and painting by hand.
- The spring fit comes from the design dimensions. Say so if nobody has test-printed it.

## Pitfalls

- **Generate head and body separately.** Cutting one mesh at the neck leaves a torn collar and chin.
- **Never use projected plaid or stripes.** They turn into blotches. Use a region with a `pattern`.
- **Draw the eyes with `eyes`.** Projected eyes come out ragged. The script refines the mesh there so they stay round.
- **Gray specks on glasses or brows** are dark edge pixels matched to gray hair. Fix them with a `shapes` box on that view, `"only": ["hair"]` and `"final": true`.
- **Gaps in the glasses frame** mean its lighter edge pixels went to hair or skin. Add a mid-gray sample such as `[72, 64, 60]` to the `glasses` region.
- **Hair color on the eyelashes:** add a `lashes` region in black, limited to boxes around the eyes in the front and side views.
- **"Neck stub is too thin":** set `spring.diameter_mm` to 6, or regenerate the body with a wider neck.
- **Image services rate-limit.** `images.py` waits and rotates over the deployments, and skips files that already exist.
- **Orca command line:** a profile must exist by its exact name, and every filament setting needs one value per color. `export` handles both.
- Descriptions from `vision_analyze` exaggerate small flaws and miss others. Confirm a reported defect on a close-up crop before fixing it.

## Verification

- `selftest.py` passes after install and after any script change.
- `check` shows an overlap of at least 0.97 on all 8 views.
- `export` shows `watertight True` on all STLs, with 2 bodies in the assembled one.
- `slice` finishes and prints its numbers.
- `deliver/preview.png` is rendered from the finished STL, so check that image, not the working files.
