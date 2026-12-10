# AI Image Generation for Krita (lite)

A Krita plugin that generates images with diffusion models, connecting to a **ComfyUI server you
run yourself**. This is a fork of [krita-ai-diffusion](https://github.com/Acly/krita-ai-diffusion):
it has no managed server installer, no model downloads, no online service, and no self-updates.

Goals:

- Support more newer models
- Retain the old UI from krita-ai-diffusion v1.54.0-pre

Non-goals:

- Cloud support
- Bundling a ComfyUI server
- In-plugin model downloads
- An NSFW filter
- Automatic plugin updates
- Windows/macOS support (tested on Linux only)
- Support for obsolete models (SD 1.5, SDXL, Flux.1, etc.)
- GGUF quantized models (ComfyUI-GGUF pack)

## Requirements

- Krita 6 (the plugin runs inside Krita's embedded Python)
- A running ComfyUI instance, local or on the network, with these custom nodes:
  - [ControlNet Preprocessors](https://github.com/Fannovel16/comfyui_controlnet_aux)
  - [IP-Adapter](https://github.com/cubiq/ComfyUI_IPAdapter_plus)
  - [ComfyUI-Tooling-Nodes](https://github.com/fukc-gihtub-20261208/comfyui-tooling-nodes) (forked)
  - [ComfyUI Inpaint Nodes](https://github.com/Acly/comfyui-inpaint-nodes)
- Model files for the base models you want to generate with (Flux 2/3, Qwen Image, Z-Image,
  Krea 2, Boogu, Fibo, MOSS, Anima, JoyAI, MiniMax H3, Ideogram, etc.). When you connect, the
  Connection tab lists exactly which models are missing for each base model it detects, and the
  plugin's `client.log` has the details.

## Installation

Build the plugin archive from a checkout, then import it into Krita:

```sh
git clone --recursive <this repository>
cd <this repository>
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/package.py    # writes krita_ai_lite-<version>.zip
```

Then in Krita: **Tools → Scripts → Import Python Plugin from File...** — select the zip, then
restart Krita.

## Configuration

1. Start ComfyUI on the machine that has the GPU.
2. In Krita: **Settings → Configure Krita → Python Plugin Settings → AI Image Generation**,
   open the **Connection** tab, enter your server URL (default `127.0.0.1:8188`), and press
   Connect. On first start the plugin also probes the ComfyUI Desktop port `127.0.0.1:8000`.
3. The plugin requires a custom authorization token if your server needs one
   ("ComfyUI Authorization Token").

On the next plugin or Krita start, the configured server is connected to automatically.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.lock
git submodule update --init
python3 scripts/githooks.py install
scripts/check.sh              # lint, types, fast tests, UI build check
```

See `AGENTS.md` for the project contract, `docs/` for records and guides.
