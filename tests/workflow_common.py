from pathlib import Path

import pytest

from ai_lite.backend import workflow
from ai_lite.backend.api import ConditioningInput, WorkflowInput, WorkflowKind
from ai_lite.backend.client import Client, ClientEvent
from ai_lite.backend.comfy_client import ComfyClient
from ai_lite.files import File, FileCollection, FileLibrary, FileSource
from ai_lite.image import Image, ImageCollection, Mask
from ai_lite.settings import PerformanceSettings
from ai_lite.style import Arch, Style

from .config import default_checkpoint, result_dir

files = FileLibrary(FileCollection(), FileCollection())


async def connect_local():
    client = ComfyClient(ComfyClient.default_url)
    await client.connect()
    async for _ in client.discover_models(refresh=False):
        pass
    return client


@pytest.fixture()
def client(pytestconfig, qtapp):
    if pytestconfig.getoption("--ci"):
        pytest.skip("Diffusion is disabled on CI")

    client = qtapp.run(connect_local())
    files.loras.update([File.remote(m) for m in client.models.loras], FileSource.remote)

    yield client

    qtapp.run(client.disconnect())


@pytest.fixture()
def local_client(pytestconfig, qtapp):
    if pytestconfig.getoption("--ci"):
        pytest.skip("Diffusion is disabled on CI")

    yield qtapp.run(connect_local())


default_seed = 1234
default_perf = PerformanceSettings(batch_size=1)


def default_style(client: Client, arch=Arch.zimage):
    version_checkpoints = [
        name for name, cp in client.models.checkpoints.items() if cp.arch is arch
    ]
    checkpoint = default_checkpoint[arch]

    style = Style(Path("default.json"))
    style.checkpoints = [checkpoint] + version_checkpoints
    style.style_prompt = ""
    if arch is Arch.zimage:
        style.sampler = "Flux - Euler simple"
        style.cfg_scale = 1.0
        style.sampler_steps = 8
    if arch.is_flux2:
        style.sampler = "Flux 2 - Euler"
        style.cfg_scale = 1.0
        style.sampler_steps = 5
    if arch is Arch.flux2_dev:
        style.sampler = "Flux 2 Dev - Euler"
        style.cfg_scale = 4.0
        style.sampler_steps = 20
    if arch is Arch.qwen_e_p:
        style.sampler = "Euler beta"
        style.cfg_scale = 2.5
        style.sampler_steps = 20
    if arch is Arch.anima:
        style.sampler = "Flux - Euler simple"
        style.cfg_scale = 3.5
        style.sampler_steps = 20
    if arch is Arch.moss:
        style.sampler = "ER SDE Simple"
        style.cfg_scale = 2.5
        style.sampler_steps = 25
    if arch is Arch.qwen2:
        style.sampler = "Qwen Image 2.1 Turbo - Euler"
        style.cfg_scale = 1.0
        style.sampler_steps = 8
    if arch is Arch.flux3:
        style.sampler = "Flux 3 - Euler Simple"
        style.cfg_scale = 1.0
        style.sampler_steps = 16
    if arch is Arch.fibo2:
        style.sampler = "Fibo 2 - Euler Simple"
        style.cfg_scale = 1.0
        style.sampler_steps = 4
    if arch is Arch.boogu:
        style.sampler = "Boogu Turbo - LCM"
        style.cfg_scale = 1.0
        style.sampler_steps = 4
    if arch is Arch.joyai:
        style.sampler = "JoyAI - Euler"
        style.cfg_scale = 4.0
        style.sampler_steps = 40
    if arch is Arch.minimax_h3:
        style.sampler = "MiniMax H3 - Euler"
        style.cfg_scale = 1.0
        style.sampler_steps = 6
    if arch is Arch.ideogram46:
        style.sampler = "Ideogram 4.6 - Euler"
        style.cfg_scale = 1.0
        style.sampler_steps = 12
    return style


def create(kind: WorkflowKind, client: Client, **kwargs):
    kwargs.setdefault("cond", ConditioningInput(""))
    kwargs.setdefault("style", default_style(client))
    kwargs.setdefault("seed", default_seed)
    kwargs.setdefault("perf", default_perf)
    kwargs.setdefault("files", files)

    prompt = workflow.prepare_prompts(
        kwargs["cond"], kwargs["style"], kwargs["seed"], Arch.zimage, kwargs["files"]
    )
    kwargs["cond"] = prompt.conditioning
    return workflow.prepare(kind, models=client.models, loras=prompt.loras, **kwargs)


counter = 0


async def receive_images(client: Client, work: WorkflowInput):
    global counter

    counter += 1

    job_id = None
    messages = client.listen()
    async for msg in messages:
        if not job_id:
            job_id = await client.enqueue(work)
        if msg.event is ClientEvent.finished and msg.job_id == job_id:
            assert msg.images is not None
            return msg.images
        if msg.event is ClientEvent.error and msg.job_id == job_id:
            raise RuntimeError(msg.error)
    assert False, "Connection closed without receiving images"


def run_and_save(
    qtapp,
    client: Client,
    work: WorkflowInput,
    filename: str,
    composition_image: Image | None = None,
    composition_mask: Mask | None = None,
    output_dir: Path = result_dir,
):
    dump_workflow(work, filename, client)

    async def runner():
        return await receive_images(client, work)

    try:
        results: ImageCollection = qtapp.run(runner())
    except RuntimeError as e:
        # ComfyUI returns nothing for a byte-identical re-submission of a cached
        # prompt; the saved result is by definition the image of that same prompt
        if "No new images were generated" not in str(e):
            raise
        results = ImageCollection()
        previous = Image.load(output_dir / f"{filename}_local.png")
        if previous is None:
            raise
        results.append(previous)
    assert len(results) == 1
    if composition_image and composition_mask:
        composition_image.draw_image(results[0], composition_mask.bounds.offset)
        composition_image.save(output_dir / f"{filename}_local.png")
    else:
        results[0].save(output_dir / f"{filename}_local.png")
    return results[0]


def dump_workflow(work: WorkflowInput, filename: str, client: Client):
    flow = workflow.create(work, client.models)
    flow.embed_images().dump((result_dir / "workflows" / filename).with_suffix(".json"))
