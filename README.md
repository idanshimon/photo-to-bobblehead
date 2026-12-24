# Photo to Bobblehead

Turn a photo of a person into a 3D-printable bobblehead: separate head and body, a spring joint in the neck, and colors painted onto the model.

You get a color 3MF for OrcaSlicer or Bambu Studio, plus STL files.

![Example: photo, design, and the finished 3D model from the front, side and back](docs/example.jpg)

*Photo, design, then the finished 3D model. The person is invented: the photo was made with AI for this example.*

Try the result: open [bobblehead_color.3mf](examples/bobblehead_color.3mf) in OrcaSlicer. The [photo](examples/photo.jpg) and [settings](examples/config.json) are there too.

## What you need

- An Apple Silicon Mac, ideally with 32 GB of memory or more
- [uv](https://docs.astral.sh/uv/) and about 8 GB of free disk space
- [OrcaSlicer](https://github.com/SoftFever/OrcaSlicer) in `/Applications`
- An AI image-editing service. The script supports Azure OpenAI. For anything else, it can print the prompts so you can run them yourself.

## Install

This is a skill for [Hermes Agent](https://hermes-agent.nousresearch.com/docs):

```bash
git clone https://github.com/idanshimon/photo-to-bobblehead ~/.hermes/skills/photo-to-bobblehead
cd ~/.hermes/skills/photo-to-bobblehead
bash scripts/setup.sh
~/.cache/photo-to-bobblehead/.venv/bin/python scripts/selftest.py
```

Setup downloads about 7.4 GB. The self-test builds a [simple test figure](docs/test-figure.png), and every line should say `PASS`.

Then send Hermes a photo and say "make a bobblehead from this photo".

Without Hermes, follow the steps in [SKILL.md](SKILL.md) by hand. The settings are explained in [references/config.md](references/config.md).

## How it works

1. An image tool turns the photo into a bobblehead design. You approve the face before anything else happens.
2. The design is split into a head and a body.
3. Hunyuan3D-2.1 builds both 3D shapes on your Mac.
4. The image tool paints four sides of each part, and the scripts put those colors on the model.
5. The scripts cut the spring holes, balance the head over the neck, and check that the mesh is solid.
6. OrcaSlicer does a trial slice, so you see the print time and filament before printing.

## Good to know

- **Your photo leaves your computer.** It goes to the image service you choose. The 3D shapes are made locally. Ask people before you upload their photo.
- **Use the 3MF for color.** Most slicers ignore color in STL files.
- **Color is slow on a single-nozzle printer.** The example above comes to about 900 filament changes and 25 hours. A figure in a plaid shirt came to about 1,780 changes and 51 hours. Printing in one color and painting by hand is usually better.
- **It's early.** Nobody has test-printed one yet, so the spring fit is unproven. The default joint is for a spring about 8 mm wide and 35 mm long. The example uses a 6 mm one because its neck is thinner.

## License

The code here is [MIT](LICENSE). The 3D model is downloaded separately and has its own license, the Tencent Hunyuan 3D 2.1 Community License, which does not cover the EU, UK or South Korea. That also applies to models made with it, including the example 3MF.
