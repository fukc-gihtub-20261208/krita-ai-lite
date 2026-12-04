import asyncio
import uuid
from pathlib import Path

import pytest

from ai_diffusion import eventloop
from ai_diffusion.backend import resources
from ai_diffusion.backend.api import (
    CheckpointInput,
    ConditioningInput,
    ImageInput,
    LoraInput,
    SamplingInput,
    WorkflowInput,
    WorkflowKind,
)
from ai_diffusion.backend.client import ClientEvent, ClientModels, resolve_arch
from ai_diffusion.backend.comfy_client import ComfyClient, parse_url, websocket_url
from ai_diffusion.backend.network import NetworkError
from ai_diffusion.files import File, FileFormat, FileLibrary
from ai_diffusion.image import Extent
from ai_diffusion.style import Arch, Style
from ai_diffusion.util import ensure

from .conftest import qtapp


@pytest.fixture()
def comfy_server(qtapp):
    """URL of a reachable ComfyUI server, or skip the test."""
    url = ComfyClient.default_url
    client = ComfyClient(url)

    async def probe():
        await client.connect()
        await client.disconnect()

    try:
        qtapp.run(probe())
    except Exception as e:
        pytest.skip(f"No ComfyUI server reachable at {url}: {e!s}")
    yield url


def make_default_work(models: ClientModels, size=512, steps=20):
    # any checkpoint the server actually has; the test only exercises job lifecycle.
    # Unique seed: ComfyUI rejects re-running a prompt hash it has already executed.
    checkpoint = next(iter(models.checkpoints))
    return WorkflowInput(
        WorkflowKind.generate,
        models=CheckpointInput(checkpoint, version=models.checkpoints[checkpoint].arch),
        images=ImageInput.from_extent(Extent(size, size)),
        conditioning=ConditioningInput("a photo of a cat", "a photo of a dog"),
        sampling=SamplingInput(
            "euler", "normal", cfg_scale=7.0, total_steps=steps, seed=int(uuid.uuid4().int % 2**31)
        ),
    )


@qtapp
async def test_connect_bad_url(comfy_server):
    client = ComfyClient("bad_url")
    with pytest.raises(NetworkError):
        await client.connect()


@pytest.mark.parametrize("cancel_point", ["after_enqueue", "after_start", "after_sampling"])
@qtapp
async def test_cancel(comfy_server: str, cancel_point):
    client = ComfyClient(comfy_server)
    await client.connect()
    async for _ in client.discover_models(refresh=False):
        pass
    job_id = None
    interrupted = False
    stage = 0

    async for msg in client.listen():
        if msg.event is ClientEvent.error:
            assert False, msg.error

        elif stage == 0:
            assert msg.event is not ClientEvent.finished
            assert msg.job_id in (job_id, "")
            if not job_id:
                job_id = await client.enqueue(make_default_work(client.models, steps=1000))
                assert client.queued_count == 1
            if not interrupted:
                if cancel_point == "after_enqueue":
                    await client.cancel([job_id])
                    interrupted = True
                if cancel_point == "after_start" and msg.event is ClientEvent.progress:
                    await client.interrupt()
                    interrupted = True
                if cancel_point == "after_sampling" and msg.progress > 0.1:
                    await client.interrupt()
                    interrupted = True
            if msg.event is ClientEvent.interrupted:
                assert msg.job_id == job_id
                assert not client.is_executing and client.queued_count == 0

                job_id = await client.enqueue(make_default_work(client.models, size=320, steps=1))
                stage = 1
                assert client.queued_count == 1
            elif msg.event is ClientEvent.progress:
                assert stage == 0

        elif stage == 1:
            assert msg.event is not ClientEvent.interrupted
            assert msg.job_id in (job_id, "")
            if msg.event is ClientEvent.finished:
                assert msg.images is not None and len(msg.images) > 0
                assert msg.images[0].extent == Extent(320, 320)
                break

    assert not client.is_executing and client.queued_count == 0


@qtapp
async def test_disconnect(comfy_server: str):
    async def listen(client: ComfyClient):
        async for msg in client.listen():
            assert msg.event is ClientEvent.connected

    client = ComfyClient(comfy_server)
    await client.connect()
    task = eventloop._loop.create_task(listen(client))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not client.is_executing and client.queued_count == 0


@pytest.mark.parametrize(
    "url,expected_http,expected_ws",
    [
        ("http://localhost:8000", "http://localhost:8000", "ws://localhost:8000"),
        ("http://localhost:8000/", "http://localhost:8000", "ws://localhost:8000"),
        ("http://localhost:8000/foo", "http://localhost:8000/foo", "ws://localhost:8000/foo"),
        ("http://127.0.0.1:1234", "http://127.0.0.1:1234", "ws://127.0.0.1:1234"),
        ("localhost:8000", "http://localhost:8000", "ws://localhost:8000"),
        ("https://localhost:8000", "https://localhost:8000", "wss://localhost:8000"),
    ],
)
def test_parse_url(url, expected_http, expected_ws):
    parsed = parse_url(url)
    assert parsed == expected_http and websocket_url(parsed) == expected_ws


def check_client_info(client: ComfyClient):
    assert client.device_info.type in ["cpu", "cuda"]
    assert client.device_info.name != ""
    assert client.device_info.vram > 0

    assert len(client.models.checkpoints) > 0
    for filename, cp in client.models.checkpoints.items():
        assert cp.filename == filename
        assert cp.filename.startswith(cp.name)
        assert cp.format in (FileFormat.checkpoint, FileFormat.diffusion)

    assert len(client.models.resources) >= len(resources.required_resource_ids)
    inpaint = client.models.for_arch(Arch.zimage).inpaint.find("default")
    assert inpaint is not None


def check_resolve_sd_version(client: ComfyClient, arch: Arch):
    checkpoint = next(cp for cp in client.models.checkpoints.values() if cp.arch == arch)
    style = Style(Path("dummy"))
    style.architecture = Arch.auto
    style.checkpoints = [checkpoint.filename]
    assert resolve_arch(style, client) == arch
    # architecture is detected from the server's model info, not the file name
    assert resolve_arch(style, None) == Arch.auto


@qtapp
async def test_info(pytestconfig, comfy_server: str):
    client = ComfyClient(comfy_server)
    await client.connect()
    async for _ in client.discover_models(refresh=False):
        pass
    check_client_info(client)
    await client.refresh()
    check_client_info(client)
    check_resolve_sd_version(client, Arch.zimage)
    check_resolve_sd_version(client, Arch.flux2_4b)


@qtapp
async def test_upload_lora(comfy_server: str, tmp_path: Path):
    lora_path = tmp_path / "test-lora.safetensors"
    lora_path.write_bytes(b"testdata" * 1024 * 1024)

    files = FileLibrary.instance()
    file = files.loras.add(File.local(lora_path, compute_hash=True))

    client = ComfyClient(comfy_server)
    await client.connect()
    async for _ in client.discover_models(refresh=False):
        pass
    if file.id in client.models.loras:
        client.models.loras.remove(file.id)

    input = make_default_work(client.models)
    assert input.models is not None
    input.models.loras = [LoraInput(file.id, 1.0, storage_id=ensure(file.hash))]

    task = asyncio.get_running_loop().create_task(client.upload_loras(input, "JOB-ID"))
    upload_progress = 0
    async for msg in client.listen():
        if msg.event is ClientEvent.upload:
            assert msg.job_id == "JOB-ID"
            assert msg.progress >= upload_progress
            upload_progress = msg.progress
            if upload_progress >= 1.0:
                break

    await task
    assert file.id in client.models.loras
