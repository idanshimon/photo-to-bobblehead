"""Image steps. Reads config.json in the project folder.

  python images.py concept <project>             ref/crop.png + ref/face.png -> ref/concept.png   (show this to the user)
  python images.py split   <project>             concept -> ref/{head,body}.png and ref/{head,body}_back.png
  python images.py paint   <project> [part:view ...]   prep guides -> prep/<part>_paint_<view>.png  (default: all 8)

Backend: Azure OpenAI image edits, signed in with `az login`.
  AOAI_ENDPOINT      https://<resource>.openai.azure.com
  AOAI_DEPLOYMENTS   comma list; calls rotate over it because each deployment has its own rate limit
Any other image-edit tool works too: use the prompts printed by --print and save to the same file names.
"""
import base64
import json
import os
import subprocess
import sys
import time

FLAT = "Flat even diffuse lighting, no cast shadow. Plain light gray background. No text."
CONCEPT = """Turn {subject} in this photo into a collectible bobblehead figurine. Ignore every other person and object. Image 2 is a close-up of the face.

LIKENESS (most important): keep the person clearly recognizable. {likeness} Do not make them younger, thinner or generic.

CLOTHING: {outfit}

FIGURE: classic bobblehead proportions, oversized head about 45 percent of total height, small solid body. Standing straight, facing exactly forward, upright and symmetrical, arms relaxed at the sides and touching the body, feet flat on a plain round black base disc. Head level and exactly centered over the body.

MADE FOR 3D PRINTING: smooth solid sculpted resin toy, hair as thick chunky sculpted shapes with no loose strands, glasses (if any) thick and attached to the face with no separate lenses, eyes painted on, no thin parts. Flat solid colors with clean borders.

VIEW: straight-on front view, orthographic, whole figure visible with margin on all sides. One figure only, no logo. """ + FLAT
HEAD = """From this bobblehead figurine, output ONLY the head as a separate finished toy part, floating alone. Keep the face, hair, accessories, colors and sculpting EXACTLY the same as the reference. Remove the body, clothing, neck and base completely. The underside of the jaw is complete, rounded and closed. No neck stump, no stand. Straight-on front view, orthographic, head perfectly level and centered, filling about 80 percent of the frame with margin on all sides. """ + FLAT
BODY = """From this bobblehead figurine, output ONLY the body and round base as a separate finished toy part, with the head removed. Keep the clothing, arms, hands, legs, shoes and base EXACTLY the same as the reference. Where the head was, show a short, wide, skin-colored cylindrical neck stub rising slightly above the collar, with a clean flat horizontal top. The neck stub is the highest point. Arms touch the torso with no gaps. Solid chunky toy, no thin parts. Straight-on front view, orthographic, perfectly upright and centered, whole part visible with margin on all sides. No head. """ + FLAT
BACK = """Show the exact BACK view of this same toy {part}, camera rotated 180 degrees behind it. Same size, same outline mirrored, same position in the frame, same colors and sculpting style. {extra} Straight-on orthographic back view, level and centered. """ + FLAT
PAINT = """Image 1 is a gray clay render of a 3D model, seen from the {view} side. Image 2 shows the correct colors of the same toy. Paint image 1 with the colors of image 2. Keep image 1's geometry pixel-exact: same outline, same position, same size, same camera angle, every edge exactly where it is. Do not move, rotate, rescale, add or remove anything. Only change color. {paint} Use flat, solid, unshaded toy-paint colors with crisp borders that follow the sculpted edges. No lighting, no shadows, no highlights. Keep the plain light gray background. No text."""
SIZE = {"head": "1024x1024", "body": "1024x1536"}
turn = 0


def edit(refs, prompt, out, size):
    global turn
    if "--print" in sys.argv:
        print(f"\n### {out}  ({size})  references: {', '.join(refs)}\n{prompt}")
        return
    if os.path.exists(out):
        print("exists, skipped:", out)
        return
    import requests
    try:
        ep, deps = os.environ["AOAI_ENDPOINT"].rstrip("/"), os.environ["AOAI_DEPLOYMENTS"].split(",")
    except KeyError as e:
        raise SystemExit(f"{e.args[0]} is not set (see the top of images.py), or use --print with another image tool")
    for _ in range(12):
        dep = deps[turn % len(deps)].strip()
        turn += 1
        tok = subprocess.run(["az", "account", "get-access-token", "--resource", "https://cognitiveservices.azure.com",
                              "--query", "accessToken", "-o", "tsv"], capture_output=True, text=True, check=True).stdout.strip()
        key = "image" if len(refs) == 1 else "image[]"
        r = requests.post(f"{ep}/openai/deployments/{dep}/images/edits?api-version=2025-04-01-preview",
                          headers={"Authorization": f"Bearer {tok}"}, timeout=600,
                          files=[(key, (f"r{i}.png", open(p, "rb").read(), "image/png")) for i, p in enumerate(refs)],
                          data={"prompt": prompt, "n": "1", "size": size, "quality": "high"})
        if r.status_code == 200:
            open(out, "wb").write(base64.b64decode(r.json()["data"][0]["b64_json"]))
            print("OK", out, flush=True)
            return
        if r.status_code != 429:
            raise SystemExit(f"{out}: {r.status_code} {r.text[:500]}")
        time.sleep(70 / len(deps))
    raise SystemExit(f"{out}: still rate limited")


def main():
    args = [a for a in sys.argv[1:] if a != "--print"]
    if len(args) < 2:
        raise SystemExit(__doc__)
    stage, proj, pick = args[0], args[1], args[2:]
    os.chdir(proj)
    c = json.load(open("config.json"))
    if stage == "concept":
        edit(["ref/crop.png", "ref/face.png"], CONCEPT.format(**{k: c["describe"][k] for k in ("subject", "likeness", "outfit")}), "ref/concept.png", SIZE["body"])
    elif stage == "split":
        edit(["ref/concept.png"], HEAD, "ref/head.png", SIZE["head"])
        edit(["ref/concept.png"], BODY, "ref/body.png", SIZE["body"])
        for p in ("head", "body"):
            edit([f"ref/{p}.png"], BACK.format(part=p, extra=c["describe"][f"{p}_back"]), f"ref/{p}_back.png", SIZE[p])
    elif stage == "paint":
        for pv in pick or [f"{p}:{v}" for p in ("head", "body") for v in ("front", "right", "back", "left")]:
            p, v = pv.split(":")
            edit([f"prep/{p}_guide_{v}.png", f"ref/{p}_back.png" if v == "back" else f"ref/{p}.png"],
                 PAINT.format(view=v, paint=c["describe"][f"{p}_paint"]), f"prep/{p}_paint_{v}.png", SIZE[p])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
