# AI Image Generation for Krita (lite)

A Krita plugin that generates images with diffusion models, connecting to a **ComfyUI server you
run yourself**. This is a lightweight fork of [krita-ai-diffusion](https://github.com/Acly/krita-ai-diffusion):
it has no managed server installer, no model downloads, no online service, and no self-updates.

## Requirements

- Krita 5.1 or newer (the plugin runs inside Krita's embedded Python)
- A running ComfyUI instance, local or on the network, with these custom nodes:
  - [ControlNet Preprocessors](https://github.com/Fannovel16/comfyui_controlnet_aux)
  - [IP-Adapter](https://github.com/cubiq/ComfyUI_IPAdapter_plus)
  - [ComfyUI-Tooling-Nodes](https://github.com/Acly/comfyui-tooling-nodes)
  - [ComfyUI Inpaint Nodes](https://github.com/Acly/comfyui-inpaint-nodes)
- Model files for the base models you want to generate with (Flux, Illustrious, Qwen Image,
  Z-Image, etc.). When you connect, the Connection tab lists exactly which models are missing for
  each base model it detects, and the plugin's `client.log` has the details.

## Installation

Copy the `ai_diffusion` folder (with its `websockets` submodule checked out) into Krita's Python
plugins directory, then enable the plugin. Run `python install.py` in a checkout of this repository
to do that automatically (it creates a symlink in Krita's `pykrita` folder).

```sh
git clone --recursive <this repository>
cd <this repository> && python install.py
```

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
uv venv .venv --python 3.12 && uv pip install -r requirements.txt
git submodule update --init
python3 scripts/githooks.py install
scripts/check.sh              # lint, types, fast tests, UI build check
```

See `AGENTS.md` for the project contract, `docs/` for records and guides.
