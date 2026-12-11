import json
from pathlib import Path
from typing import Any

import pytest

from ai_lite.backend import workflow
from ai_lite.backend.api import (
    CheckpointInput,
    ConditioningInput,
    ControlInput,
    CustomWorkflowInput,
    FillMode,
    ImageInput,
    InpaintMode,
    InpaintParams,
    LoraInput,
    RegionInput,
    SamplingInput,
    UpscaleInput,
    WorkflowInput,
    WorkflowKind,
)
from ai_lite.backend.client import CheckpointInfo, Client, ClientEvent, ClientModels
from ai_lite.backend.comfy_workflow import ComfyWorkflow
from ai_lite.backend.resources import ControlMode, ResourceId, ResourceKind, resource_id
from ai_lite.backend.workflow import detect_inpaint
from ai_lite.files import File, FileCollection, FileFormat, FileLibrary, FileSource
from ai_lite.image import Bounds, Extent, Image, Mask
from ai_lite.pose import Pose
from ai_lite.settings import PerformanceSettings
from ai_lite.style import Arch, Style, Styles
from ai_lite.util import ensure

from .config import default_checkpoint, image_dir, reference_dir, result_dir, test_dir
from .workflow_common import client as client  # noqa: PLC0414
from .workflow_common import (
    create,
    default_perf,
    default_seed,
    default_style,
    dump_workflow,
    receive_images,
    run_and_save,
)
from .workflow_common import local_client as local_client  # noqa: PLC0414

_default_conditioning = ConditioningInput("")


def automatic_inpaint(
    image_extent: Extent,
    bounds: Bounds,
    sd_ver: Arch = Arch.zimage,
    cond: ConditioningInput = _default_conditioning,
):
    mode = workflow.detect_inpaint_mode(image_extent, bounds)
    params = detect_inpaint(mode, bounds, sd_ver, cond, strength=1.0)
    params.grow = max(25, int(bounds.width * 0.1))
    params.feather = max(51, int(bounds.width * 0.2))
    params.blend = 25
    return params


def test_inpaint_params():
    bounds = Bounds(0, 0, 100, 100)
    no_cond = ConditioningInput("")

    a = detect_inpaint(InpaintMode.fill, bounds, Arch.zimage, no_cond, 1.0)
    assert a.fill is FillMode.blur and a.use_inpaint_model

    b = detect_inpaint(InpaintMode.add_object, bounds, Arch.zimage, no_cond, 1.0)
    assert b.fill is FillMode.neutral

    c = detect_inpaint(InpaintMode.replace_background, bounds, Arch.anima, no_cond, 1.0)
    assert c.fill is FillMode.replace and c.use_inpaint_model

    g = detect_inpaint(InpaintMode.fill, bounds, Arch.zimage, no_cond, 0.9)
    assert g.fill is FillMode.blur and not g.use_inpaint_model

    prompt = ConditioningInput("prompt")
    prompt.edit_reference = True
    f = detect_inpaint(InpaintMode.fill, bounds, Arch.zimage, prompt, 1.0)
    assert f.fill is FillMode.none


def test_anima_lllite_control_workflow():
    w = ComfyWorkflow()
    models = ClientModels()
    models.resources[resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.universal)] = (
        "anima-lllite-anytest.safetensors"
    )
    cond = workflow.ConditioningOutput(workflow.Output(2, 0), workflow.Output(3, 0))
    control = workflow.Control(
        ControlMode.blur,
        workflow.ImageOutput(Image.create(Extent(16, 16))),
        strength=0.5,
        range=(0.1, 0.8),
    )

    model, result = workflow.apply_control(
        w,
        workflow.Output(1, 0),
        cond,
        [control],
        Extent(64, 64),
        workflow.Output(4, 0),
        models.for_arch(Arch.anima),
    )

    assert result == cond
    assert w.root[str(model.node)]["class_type"] == "ETN_control_apply"
    assert w.root[str(model.node)]["inputs"]["control_net"] == [str(model.node - 1), 1]
    assert w.root[str(model.node - 1)]["inputs"]["weights"] == "anima-lllite-anytest.safetensors"
    assert any(n["class_type"] == "ETN_control_load" for n in w.root.values())
    assert not any(n["class_type"] == "ControlNetLoader" for n in w.root.values())


def test_moss_image_workflow():
    w = ComfyWorkflow()
    models = ClientModels()
    models.checkpoints = {
        "MOSS": CheckpointInfo(
            "moss_image_sft_int8_convrot.safetensors", Arch.moss, FileFormat.diffusion
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen_35_9b")] = (
        "qwen3.5_9b_int8_convrot.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.moss, "default")] = (
        "flux2-vae_small.safetensors"
    )

    checkpoint = CheckpointInput("MOSS", Arch.moss, rescale_cfg=0)
    model, clip, _vae = workflow.load_checkpoint_with_lora(w, checkpoint, models)
    cond = workflow.ConditioningOutput(
        w.clip_text_encode(clip.model, "a test"), w.clip_text_encode(clip.model, "")
    )
    latents = w.empty_latent_image(Extent(1024, 1024), Arch.moss)
    w.sampler_custom_advanced(
        model,
        cond,
        latents,
        Arch.moss,
        sampler="er_sde",
        scheduler="simple",
        steps=25,
        cfg=2.5,
        extent=Extent(1024, 1024),
    )

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["UNETLoader"]["unet_name"] == "moss_image_sft_int8_convrot.safetensors"
    assert loaders["CLIPLoader"]["type"] == "moss_image"
    assert loaders["VAELoader"]["vae_name"] == "flux2-vae_small.safetensors"
    assert loaders["EmptyFlux2LatentImage"]["width"] == 1024
    assert "ReferenceLatent" not in loaders
    assert "CFGGuider" in loaders and "BasicGuider" not in loaders
    assert loaders["BasicScheduler"]["scheduler"] == "simple"
    assert loaders["KSamplerSelect"]["sampler_name"] == "er_sde"
    slg = loaders["SkipLayerGuidanceDiTSimple"]
    assert slg["single_layers"] == "22" and abs(slg["end_percent"] - 0.5) < 1e-9


def _flux3_models() -> ClientModels:
    models = ClientModels()
    models.checkpoints = {
        "F3K": CheckpointInfo(
            "flux3_image_klein_sd_int8_convrot.safetensors", Arch.flux3, FileFormat.diffusion
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_4b")] = (
        "qwen3vl_4b_int8_convrot.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.flux3, "default")] = "flux2-vae.safetensors"
    return models


def test_flux3_klein_workflow():
    w = ComfyWorkflow()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("F3K", Arch.flux3, rescale_cfg=0), _flux3_models()
    )
    cond = workflow.Conditioning(
        workflow.TextPrompt("a fox", ""), workflow.TextPrompt("bad", ""), edit_reference=True
    )
    image = w.load_image(Image.create(Extent(1024, 1024)))
    prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, image)
    w.sampler_custom_advanced(
        model,
        prompt,
        w.empty_latent_image(Extent(1024, 1024), Arch.flux3),
        Arch.flux3,
        sampler="euler",
        scheduler="simple",
        steps=16,
        cfg=1.0,
        extent=Extent(1024, 1024),
    )
    nodes = list(w.root.values())
    loaders = {n["class_type"]: n["inputs"] for n in nodes}

    assert loaders["UNETLoader"]["unet_name"] == "flux3_image_klein_sd_int8_convrot.safetensors"
    assert loaders["CLIPLoader"]["type"] == "flux3"
    assert loaders["VAELoader"]["vae_name"] == "flux2-vae.safetensors"
    # like the templates: rely on the shift from the model config
    assert "ModelSamplingFlux" not in loaders
    assert loaders["KSamplerSelect"]["sampler_name"] == "euler"
    assert loaders["BasicScheduler"]["scheduler"] == "simple"
    assert "FluxGuidance" not in loaders
    assert loaders["BasicGuider"]  # cfg 1.0 -> no CFGGuider
    assert "CFGGuider" not in loaders
    # official recipe: plain CLIPTextEncode + ReferenceMultiLatent with the canvas as image0
    texts = [n["inputs"]["text"] for n in w.root.values() if n["class_type"] == "CLIPTextEncode"]
    assert texts == ["a fox", "bad"]
    assert loaders["ReferenceMultiLatent"]["images.image0"] == [str(image.node), image.output]
    assert loaders["ReferenceMultiLatent"]["resolution"] == "resize"
    assert loaders["ReferenceMultiLatent"]["resolution.megapixels"] == pytest.approx(1.0)
    assert "ReferenceLatent" not in loaders
    assert latent is None


def test_flux3_klein_references():
    w = ComfyWorkflow()
    _model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("F3K", Arch.flux3, rescale_cfg=0), _flux3_models()
    )
    ref_image = w.load_image(Image.create(Extent(512, 512)))
    control = [workflow.Control(ControlMode.reference, workflow.ImageOutput(ref_image))]
    cond = workflow.Conditioning(
        workflow.TextPrompt("add the cat from <ref_image_1>", ""),
        workflow.TextPrompt("", ""),
        edit_reference=False,
        control=control,
    )
    _prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, None)
    node = next(n["inputs"] for n in w.root.values() if n["class_type"] == "ReferenceMultiLatent")
    assert node["images.image0"] == [str(ref_image.node), ref_image.output]  # layer = ref 0
    assert latent is None

    w = ComfyWorkflow()
    _model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("F3K", Arch.flux3, rescale_cfg=0), _flux3_models()
    )
    cond = workflow.Conditioning(
        workflow.TextPrompt("add the cat from <ref_image_1>", ""),
        workflow.TextPrompt("", ""),
        edit_reference=True,
        control=control,
    )
    image = w.load_image(Image.create(Extent(1024, 1024)))
    _prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, image)
    node = next(n["inputs"] for n in w.root.values() if n["class_type"] == "ReferenceMultiLatent")
    assert node["images.image0"] == [str(image.node), image.output]  # canvas = ref 0
    assert node["images.image1"] == [str(ref_image.node), ref_image.output]  # layer = ref 1


def _fibo2_node(w: ComfyWorkflow, type: str):
    nodes = [n for n in w.root.values() if n["class_type"] == type]
    assert len(nodes) == 1, f"Expected exactly one {type} node, found {len(nodes)}"
    return nodes[0]


def _fibo2_models(checkpoint: str):
    models = ClientModels()
    models.checkpoints = {checkpoint: CheckpointInfo(checkpoint, Arch.fibo2, FileFormat.diffusion)}
    models.resources = {
        resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_4b"): (
            "qwen3vl_4b_int8_convrot.safetensors"
        ),
        resource_id(ResourceKind.vae, Arch.fibo2, "default"): "flux2-vae.safetensors",
    }
    return models


def _create_fibo2_workflow(
    kind: WorkflowKind,
    cfg: float = 1.0,
    steps: int = 4,
    canvas: Image | Extent | None = None,
    cond: ConditioningInput | None = None,
    edit_reference: bool = False,
):
    files = FileLibrary(FileCollection(), FileCollection())
    checkpoint = default_checkpoint[Arch.fibo2]
    models = _fibo2_models(checkpoint)
    style = Style(Path("default.json"))
    style.checkpoints = [checkpoint]
    style.sampler = "Fibo 2 - Euler Simple"
    style.sampler_steps = steps
    style.cfg_scale = cfg
    cond = cond or ConditioningInput("restore the photo")
    cond.edit_reference = edit_reference
    prepared = workflow.prepare_prompts(cond, style, default_seed, Arch.fibo2, files=files)
    i = workflow.prepare(
        kind,
        canvas if canvas is not None else Extent(1024, 1024),
        prepared.conditioning,
        style,
        default_seed,
        models,
        files,
        default_perf,
        loras=prepared.loras,
    )
    return workflow.create(i, models)


def test_fibo2_workflow():
    w = _create_fibo2_workflow(WorkflowKind.generate)
    assert _fibo2_node(w, "UNETLoader")["inputs"]["unet_name"] == default_checkpoint[Arch.fibo2]
    assert (
        _fibo2_node(w, "CLIPLoader")["inputs"]["clip_name"] == "qwen3vl_4b_int8_convrot.safetensors"
    )
    assert _fibo2_node(w, "CLIPLoader")["inputs"]["type"] == "fibo2"
    assert _fibo2_node(w, "VAELoader")["inputs"]["vae_name"] == "flux2-vae.safetensors"
    assert _fibo2_node(w, "EmptyFlux2LatentImage")["inputs"]["width"] == 1024

    te = _fibo2_node(w, "TextEncodeFibo2")["inputs"]
    assert te["prompt"].startswith("restore the photo")
    assert te["negative_prompt"] == ""
    assert te["width"] == 1024 and te["height"] == 1024
    assert "images" not in te and "images.image_1" not in te  # plain t2i has no references

    assert _fibo2_node(w, "BasicGuider") is not None
    assert _fibo2_node(w, "KSamplerSelect")["inputs"]["sampler_name"] == "euler"
    assert _fibo2_node(w, "BasicScheduler")["inputs"]["scheduler"] == "simple"
    forbidden = ("ReferenceLatent", "FluxGuidance", "ModelSampling", "CFGGuider")
    assert not any(n["class_type"].startswith(forbidden) for n in w.root.values())


def test_fibo2_edit_workflow():
    w = _create_fibo2_workflow(
        WorkflowKind.refine,
        canvas=Image.create(Extent(1024, 1024)),
        edit_reference=True,
    )
    te = _fibo2_node(w, "TextEncodeFibo2")["inputs"]
    assert isinstance(te["images.image_1"], list), "canvas image must feed image_1"
    assert isinstance(te["vae"], list), "vae is required to make reference latents"
    assert "images.image_2" not in te
    assert te["width"] == 1024 and te["height"] == 1024
    # edit references travel inside the conditioning from the text encoder node
    forbidden = ("ReferenceLatent", "FluxGuidance", "ModelSampling")
    assert not any(n["class_type"].startswith(forbidden) for n in w.root.values())


def test_fibo2_dev_workflow():
    w = _create_fibo2_workflow(WorkflowKind.generate, cfg=5.0, steps=50)
    assert _fibo2_node(w, "CFGGuider")["inputs"]["cfg"] == pytest.approx(5.0)
    assert _fibo2_node(w, "BasicScheduler")["inputs"]["steps"] == 50


def _boogu_models():
    models = ClientModels()
    models.checkpoints = {
        "BOOGU_TURBO": CheckpointInfo(
            "boogu_image_turbo_fp8_scaled.safetensors", Arch.boogu, FileFormat.diffusion
        ),
        "BOOGU_EDIT": CheckpointInfo(
            "boogu_image_edit_fp8_scaled.safetensors", Arch.boogu, FileFormat.diffusion
        ),
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_8b")] = (
        "qwen3vl_8b_fp8_scaled.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.boogu, "default")] = "ae.safetensors"
    return models


def test_boogu_t2i_workflow():
    w = ComfyWorkflow()
    models = _boogu_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("BOOGU_TURBO", Arch.boogu), models
    )
    cond = workflow.Conditioning(workflow.TextPrompt("a fox", ""), workflow.TextPrompt("", ""))
    prompt, _ = workflow.encode_prompt(w, cond, clip, vae, None)
    latents = w.empty_latent_image(Extent(1024, 1024), Arch.boogu)
    w.sampler_custom_advanced(
        model,
        prompt,
        latents,
        Arch.boogu,
        sampler="lcm",
        scheduler="sgm_uniform",
        steps=4,
        cfg=1.0,
        extent=Extent(1024, 1024),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    nodes = list(w.root.values())
    loaders = {n["class_type"]: n["inputs"] for n in nodes}
    assert loaders["UNETLoader"]["unet_name"] == "boogu_image_turbo_fp8_scaled.safetensors"
    assert loaders["CLIPLoader"]["type"] == "boogu"
    assert loaders["VAELoader"]["vae_name"] == "ae.safetensors"
    assert loaders["EmptyLatentImage"]["width"] == 1024
    # like the t2i template: plain text conditioning, no references, no shift for turbo
    assert "TextEncodeBooguEdit" not in loaders
    assert "ModelSamplingAuraFlow" not in loaders
    assert any(n["class_type"] == "CLIPTextEncode" for n in nodes)
    assert loaders["BasicGuider"]  # cfg 1.0 -> no CFGGuider
    assert "CFGGuider" not in loaders
    assert loaders["KSamplerSelect"]["sampler_name"] == "lcm"
    assert loaders["BasicScheduler"]["scheduler"] == "sgm_uniform"
    assert loaders["BasicScheduler"]["model"] == [node_id("UNETLoader"), 0]
    assert loaders["BasicGuider"]["model"] == [node_id("UNETLoader"), 0]


def test_boogu_edit_workflow():
    w = ComfyWorkflow()
    models = _boogu_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("BOOGU_EDIT", Arch.boogu), models
    )
    image = w.empty_image(Extent(64, 64), 0)
    cond = workflow.Conditioning(
        workflow.TextPrompt("remove the hat", ""),
        workflow.TextPrompt("blurry", ""),
        edit_reference=True,
    )
    prompt, _ = workflow.encode_prompt(w, cond, clip, vae, None, image)
    latents = w.empty_latent_image(Extent(64, 64), Arch.boogu)
    w.sampler_custom_advanced(
        model,
        prompt,
        latents,
        Arch.boogu,
        sampler="dpmpp_2m",
        scheduler="simple",
        steps=25,
        cfg=3.5,
        extent=Extent(64, 64),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["CLIPLoader"]["type"] == "boogu"
    assert "ReferenceLatent" not in loaders

    # like the edit template: single node provides pos+neg conditioning
    text_encode = loaders["TextEncodeBooguEdit"]
    assert text_encode["clip"] == [node_id("CLIPLoader"), 0]
    assert text_encode["vae"] == [node_id("VAELoader"), 0]
    assert text_encode["images.image_1"] == [str(image.node), image.output]
    assert text_encode["prompt"] == "remove the hat"
    assert text_encode["negative_prompt"] == "blurry"

    # non-turbo checkpoints are sampled with the AuraFlow timestep shift
    assert abs(loaders["ModelSamplingAuraFlow"]["shift"] - 3.16) < 1e-9
    guider = loaders["CFGGuider"]
    assert guider["positive"] == [node_id("TextEncodeBooguEdit"), 0]
    assert guider["negative"] == [node_id("TextEncodeBooguEdit"), 1]
    assert guider["model"] == [node_id("ModelSamplingAuraFlow"), 0]
    assert loaders["BasicScheduler"]["model"] == [node_id("ModelSamplingAuraFlow"), 0]


def test_boogu_checkpoint_detection():
    # this fork requires server-reported architecture info; no filename guessing
    assert Arch.from_string("boogu") is Arch.boogu
    assert Arch.from_string("boogu-image") is Arch.boogu
    assert Arch.from_string("qwen-image") is not Arch.boogu


def test_flux2_dev_checkpoint_detection():
    assert Arch.from_string("flux2", "dev") is Arch.flux2_dev
    assert Arch.from_string("flux2", "klein-9b") is not Arch.flux2_dev
    assert Arch.from_string("flux2") is not Arch.flux2_dev


def test_joyai_checkpoint_detection():
    assert Arch.from_string("joyimage") is Arch.joyai
    assert Arch.from_string("qwen-image") is not Arch.joyai


def test_minimax_h3_checkpoint_detection():
    assert Arch.from_string("minimax-h3-image") is Arch.minimax_h3
    assert Arch.from_string("minimax_h3_image") is Arch.minimax_h3
    assert Arch.from_string("qwen-image") is not Arch.minimax_h3


def test_text_encoder_search_path_ambiguity():
    # a joyimage-tuned file must not satisfy the generic qwen_3vl_8b id,
    # and must not miss its own, whichever order the server reports them in
    from ai_lite.backend.comfy_client import find_model

    files = [
        "qwen3vl_8b_joyimage_edit_int8_convrot.safetensors",
        "qwen3vl_8b_int8_convrot.safetensors",
    ]
    kind = ResourceKind.text_encoder
    for ordering in (files, list(reversed(files))):
        generic = find_model(ordering, ResourceId(kind, Arch.all, "qwen_3vl_8b"))
        assert generic == "qwen3vl_8b_int8_convrot.safetensors"
        specific = find_model(ordering, ResourceId(kind, Arch.all, "qwen3vl_8b_joyimage"))
        assert specific == "qwen3vl_8b_joyimage_edit_int8_convrot.safetensors"


def _flux2_dev_models():
    models = ClientModels()
    models.checkpoints = {
        "F2DEV": CheckpointInfo("flux2-dev_i8.safetensors", Arch.flux2_dev, FileFormat.diffusion)
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "mistral_3_small")] = (
        "mistral_3_small_flux2_i8.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.flux2_dev, "default")] = (
        "full_encoder_small_decoder.safetensors"
    )
    models.resources[resource_id(ResourceKind.lora, Arch.flux2_dev, "turbo")] = (
        "Flux_2-Turbo-LoRA_comfyui.safetensors"
    )
    return models


def test_flux2_dev_workflow():
    w = ComfyWorkflow()
    models = _flux2_dev_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("F2DEV", Arch.flux2_dev), models
    )
    cond = workflow.Conditioning(
        workflow.TextPrompt("a ship at sea", ""), workflow.TextPrompt("", "")
    )
    prompt, _ = workflow.encode_prompt(w, cond, clip, vae, None)
    latents = w.empty_latent_image(Extent(1024, 1024), Arch.flux2_dev)
    w.sampler_custom_advanced(
        model,
        prompt,
        latents,
        Arch.flux2_dev,
        sampler="euler",
        scheduler="flux2",
        steps=20,
        cfg=4.0,
        extent=Extent(1024, 1024),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["UNETLoader"]["unet_name"] == "flux2-dev_i8.safetensors"
    assert loaders["CLIPLoader"]["type"] == "flux2"
    assert loaders["CLIPLoader"]["clip_name"] == "mistral_3_small_flux2_i8.safetensors"
    assert loaders["VAELoader"]["vae_name"] == "full_encoder_small_decoder.safetensors"
    assert loaders["EmptyFlux2LatentImage"]["width"] == 1024
    assert loaders["Flux2Scheduler"]["steps"] == 20

    # like the t2i template: guidance-distilled sampling, no CFG guider
    assert loaders["FluxGuidance"]["conditioning"] == [node_id("CLIPTextEncode"), 0]
    assert abs(loaders["FluxGuidance"]["guidance"] - 4.0) < 1e-9
    assert loaders["BasicGuider"]["conditioning"] == [node_id("FluxGuidance"), 0]
    assert "CFGGuider" not in loaders


def test_flux2_dev_edit_workflow():
    w = ComfyWorkflow()
    models = _flux2_dev_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("F2DEV", Arch.flux2_dev), models
    )
    image = w.empty_image(Extent(64, 64), 0)
    cond = workflow.Conditioning(
        workflow.TextPrompt("make it night", ""),
        workflow.TextPrompt("", ""),
        edit_reference=True,
    )
    prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, image)
    assert latent is not None  # the encoded input image is sampled at full denoise
    w.sampler_custom_advanced(
        model,
        prompt,
        latent,
        Arch.flux2_dev,
        sampler="euler",
        scheduler="flux2",
        steps=20,
        cfg=4.0,
        extent=Extent(64, 64),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["VAEEncode"]["pixels"] == [str(image.node), image.output]
    refs = [n for n in w.root.values() if n["class_type"] == "ReferenceLatent"]
    assert len(refs) == 2  # positive and negative carry the reference
    for ref in refs:
        assert ref["inputs"]["latent"] == [node_id("VAEEncode"), 0]


def test_flux2_dev_turbo_job():
    """The turbo sampler preset resolves and loads the official Turbo LoRA."""
    style = ensure(Style.load(Styles.default_builtin_folder / "flux2-dev.json"))
    style.sampler = "Flux 2 Dev Turbo - Euler"
    style.sampler_steps = 8
    style.checkpoints = ["F2DEV"]
    models = _flux2_dev_models()

    cond = ConditioningInput("a fox")
    job = workflow.prepare(
        WorkflowKind.generate,
        Extent(64, 64),
        cond,
        style,
        seed=7,
        models=models,
        files=FileLibrary(FileCollection(), FileCollection()),
        perf=PerformanceSettings(),
    )
    assert LoraInput("Flux_2-Turbo-LoRA_comfyui.safetensors", 1.0) in ensure(job.models).loras
    sampling = ensure(job.sampling)
    assert sampling.sampler == "euler"
    assert sampling.scheduler == "flux2"
    assert sampling.total_steps == 8
    assert abs(sampling.cfg_scale - 4.0) < 1e-9


def _minimax_models():
    models = ClientModels()
    models.checkpoints = {
        "MMH3": CheckpointInfo(
            "minimax_h3_image_pruned_int8_convrot.safetensors",
            Arch.minimax_h3,
            FileFormat.diffusion,
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen3vl_32b_minimax")] = (
        "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.minimax_h3, "default")] = (
        "minimax_h3_image_vae_fp16.safetensors"
    )
    return models


def _minimax_graph():
    w = ComfyWorkflow()
    models = _minimax_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("MMH3", Arch.minimax_h3), models
    )
    return w, model, clip, vae


def test_minimax_h3_t2i_workflow():
    w, model, clip, vae = _minimax_graph()
    cond = workflow.Conditioning(workflow.TextPrompt("a ship at sea", ""), None)
    prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, width=1024, height=1024)
    assert latent is not None  # the conditioning node provides the zeroed latent
    w.sampler_custom_advanced(
        model,
        prompt,
        latent,
        Arch.minimax_h3,
        sampler="euler",
        scheduler="simple",
        steps=6,
        cfg=1.0,
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["UNETLoader"]["unet_name"] == "minimax_h3_image_pruned_int8_convrot.safetensors"
    assert loaders["CLIPLoader"]["type"] == "minimax"
    assert loaders["CLIPLoader"]["clip_name"] == "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
    assert loaders["VAELoader"]["vae_name"] == "minimax_h3_image_vae_fp16.safetensors"

    te = loaders["MiniMaxH3ImageConditioning"]
    assert te["clip"] == [node_id("CLIPLoader"), 0]
    assert te["vae"] == [node_id("VAELoader"), 0]
    assert te["prompt"] == "a ship at sea"
    assert te["width"] == 1024 and te["height"] == 1024
    assert not any(k.startswith("images.") for k in te)

    # sample from the node's latent, cfg-free as in the template
    assert [str(latent.node), latent.output] == [node_id("MiniMaxH3ImageConditioning"), 1]
    assert loaders["BasicGuider"]["conditioning"] == [node_id("MiniMaxH3ImageConditioning"), 0]
    assert "CFGGuider" not in loaders


def test_minimax_h3_edit_workflow():
    w, model, clip, vae = _minimax_graph()
    image = w.empty_image(Extent(64, 64), 0)
    cond = workflow.Conditioning(
        workflow.TextPrompt("replace the taxi with an ice-cream truck", ""),
        None,
        edit_reference=True,
    )
    prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, image, width=64, height=64)
    assert latent is not None  # the conditioning node provides the zeroed latent
    w.sampler_custom_advanced(
        model,
        prompt,
        latent,
        Arch.minimax_h3,
        sampler="euler",
        scheduler="simple",
        steps=6,
        cfg=1.0,
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    te = {n["class_type"]: n["inputs"] for n in w.root.values()}["MiniMaxH3ImageConditioning"]
    # references are 1-based; image_1 is the picture to edit
    assert te["images.image_1"] == [str(image.node), image.output]
    assert not any(k == "images.image_0" or k == "images.image_2" for k in te)
    assert [str(latent.node), latent.output] == [node_id("MiniMaxH3ImageConditioning"), 1]

    # zeroed-out positive stands in for the unused negative
    zero = next(n for n in w.root.values() if n["class_type"] == "ConditioningZeroOut")
    assert zero["inputs"]["conditioning"] == [node_id("MiniMaxH3ImageConditioning"), 0]


def _joyai_models():
    models = ClientModels()
    models.checkpoints = {
        "JOYAI": CheckpointInfo(
            "joyai_image_edit_int8_convrot.safetensors", Arch.joyai, FileFormat.diffusion
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen3vl_8b_joyimage")] = (
        "qwen3vl_8b_joyimage_edit_int8_convrot.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.joyai, "default")] = (
        "wan_2.1_vae.safetensors"
    )
    return models


def test_joyai_edit_workflow():
    w = ComfyWorkflow()
    models = _joyai_models()
    model, clip, vae = workflow.load_checkpoint_with_lora(
        w, CheckpointInput("JOYAI", Arch.joyai), models
    )
    image = w.empty_image(Extent(64, 64), 0)
    cond = workflow.Conditioning(
        workflow.TextPrompt("change the background to a glacial scene", ""),
        workflow.TextPrompt("blurry", ""),
        edit_reference=True,
    )
    prompt, latent = workflow.encode_prompt(w, cond, clip, vae, None, image)
    assert latent is None  # the image conditions via the text encoder only
    latents = w.empty_latent_image(Extent(64, 64), Arch.joyai)
    w.sampler_custom_advanced(
        model,
        prompt,
        latents,
        Arch.joyai,
        sampler="euler",
        scheduler="normal",
        steps=40,
        cfg=4.0,
        extent=Extent(64, 64),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    loaders = {n["class_type"]: n["inputs"] for n in w.root.values()}
    assert loaders["UNETLoader"]["unet_name"] == "joyai_image_edit_int8_convrot.safetensors"
    assert loaders["CLIPLoader"]["type"] == "joyimage"
    assert loaders["CLIPLoader"]["clip_name"] == "qwen3vl_8b_joyimage_edit_int8_convrot.safetensors"
    assert loaders["VAELoader"]["vae_name"] == "wan_2.1_vae.safetensors"
    assert loaders["EmptySD3LatentImage"]["width"] == 64

    # the edit-recipe CFG normalization is applied to the model
    assert loaders["CFGNorm"]["model"] == [node_id("UNETLoader"), 0]
    assert abs(loaders["CFGNorm"]["strength"] - 1.0) < 1e-9
    assert loaders["CFGGuider"]["model"] == [node_id("CFGNorm"), 0]
    assert loaders["BasicScheduler"]["model"] == [node_id("CFGNorm"), 0]

    # like the edit template: separate nodes for positive and negative,
    # both carrying the input image as the reference
    tees = [n for n in w.root.values() if n["class_type"] == "TextEncodeJoyImageEdit"]
    assert len(tees) == 2
    for tee in tees:
        assert tee["inputs"]["clip"] == [node_id("CLIPLoader"), 0]
        assert tee["inputs"]["vae"] == [node_id("VAELoader"), 0]
        assert tee["inputs"]["images.image0"] == [str(image.node), image.output]

    def node_key(node):
        return next(k for k, n in w.root.items() if n is node)

    positive = next(
        t for t in tees if t["inputs"]["prompt"] == "change the background to a glacial scene"
    )
    negative = next(t for t in tees if t["inputs"]["prompt"] == "blurry")
    assert loaders["CFGGuider"]["positive"] == [node_key(positive), 0]
    assert loaders["CFGGuider"]["negative"] == [node_key(negative), 0]


def _moss_models(with_edit_adapter=False):
    models = ClientModels()
    models.checkpoints = {
        "MOSS": CheckpointInfo(
            "moss_image_sft_int8_convrot.safetensors", Arch.moss, FileFormat.diffusion
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen_35_9b")] = (
        "qwen3.5_9b_int8_convrot.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.moss, "default")] = (
        "flux2-vae_small.safetensors"
    )
    if with_edit_adapter:
        models.resources[resource_id(ResourceKind.lora, Arch.moss, "edit")] = (
            "moss_image_edit_lora_rank_64_bf16.safetensors"
        )
    return models


def _moss_style():
    style = ensure(Style.load(Styles.default_builtin_folder / "moss-sft.json"))
    style.checkpoints = ["MOSS"]
    return style


def test_moss_image_edit_job():
    """Edit mode uses the same style settings as generate, plus the edit adapter LoRA."""
    models = _moss_models(with_edit_adapter=True)
    style = _moss_style()

    cond = ConditioningInput("make it night", is_editing=True, edit_reference=True)
    job = workflow.prepare(
        WorkflowKind.refine,
        Image.create(Extent(64, 64)),
        cond,
        style,
        seed=7,
        models=models,
        files=FileLibrary(FileCollection(), FileCollection()),
        perf=PerformanceSettings(),
    )
    sampling = ensure(job.sampling)
    assert sampling.sampler == "er_sde"
    assert sampling.scheduler == "simple"
    assert sampling.total_steps == style.sampler_steps
    assert abs(sampling.cfg_scale - style.cfg_scale) < 1e-9
    assert job.conditioning and job.conditioning.edit_reference
    assert (
        LoraInput("moss_image_edit_lora_rank_64_bf16.safetensors", 1.0) in ensure(job.models).loras
    )


def test_moss_image_edit_workflow():
    models = _moss_models()
    checkpoint = CheckpointInput(
        "MOSS",
        Arch.moss,
        rescale_cfg=0,
        loras=[LoraInput("moss_image_edit_lora_rank_64_bf16.safetensors", 1.0)],
    )

    w = ComfyWorkflow()
    model, clip, vae = workflow.load_checkpoint_with_lora(w, checkpoint, models, True)
    image = w.empty_image(Extent(64, 64), 0)
    cond = w.text_encode_moss_edit(clip.model, vae, [image], "make it night", "daylight")
    w.sampler_custom_advanced(
        model,
        cond,
        w.empty_latent_image(Extent(64, 64), Arch.moss),
        Arch.moss,
        sampler="er_sde",
        scheduler="simple",
        steps=25,
        cfg=2.5,
        extent=Extent(64, 64),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    nodes = list(w.root.values())
    assert node_id("TextEncodeMOSSImageEdit")
    assert not any(n["class_type"].startswith("TextEncodeMOSSImageOstris") for n in nodes)
    assert not any(n["class_type"] == "MOSSImageOstrisEditModelPatch" for n in nodes)
    # edit adapters are loaded model-only
    lora = w.root[node_id("LoraLoaderModelOnly")]
    assert lora["inputs"]["model"] == [node_id("UNETLoader"), 0]
    assert lora["inputs"]["lora_name"] == "moss_image_edit_lora_rank_64_bf16.safetensors"
    # the official edit recipe applies SLG over all of sampling
    slg = next(n for n in nodes if n["class_type"] == "SkipLayerGuidanceDiTSimple")
    assert slg["inputs"]["single_layers"] == "22" and abs(slg["inputs"]["end_percent"] - 1.0) < 1e-9

    tees = [n for n in nodes if n["class_type"] == "TextEncodeMOSSImageEdit"]
    assert len(tees) == 2  # positive and negative carry the same references
    for tee in tees:
        assert tee["inputs"]["clip"] == [node_id("CLIPLoader"), 0]
        assert tee["inputs"]["vae"] == [node_id("VAELoader"), 0]
        assert tee["inputs"]["edit_format"] == "Moss-Image-Edit"
        assert abs(tee["inputs"]["image_strength"] - 1.0) < 1e-9
        assert tee["inputs"]["images.image_0"] == [node_id("EmptyImage"), 0]
        assert "images.image_1" not in tee["inputs"]


def test_moss_image_latent_edit_workflow():
    models = _moss_models()
    checkpoint = CheckpointInput("MOSS", Arch.moss, rescale_cfg=0)

    w = ComfyWorkflow()
    _model, _clip, _vae = workflow.load_checkpoint_with_lora(w, checkpoint, models, False)

    nodes = list(w.root.values())
    assert all(n["class_type"] != "TextEncodeMOSSImageEdit" for n in nodes)
    # the plain model path patches with the t2i SLG variant (first half of sampling)
    slg = next(n for n in nodes if n["class_type"] == "SkipLayerGuidanceDiTSimple")
    assert slg["inputs"]["single_layers"] == "22" and abs(slg["inputs"]["end_percent"] - 0.5) < 1e-9


def test_moss_image_edit_prompts():
    files = FileLibrary(FileCollection(), FileCollection())
    style = _moss_style()

    cond = ConditioningInput("inpaint prompt")
    result = workflow.prepare_prompts(
        cond, style, 1, Arch.moss, InpaintMode.remove_object, files=files
    )
    assert result.conditioning.positive == "inpaint prompt"
    assert not result.conditioning.edit_reference

    cond = ConditioningInput("inpaint prompt", is_editing=True)
    result = workflow.prepare_prompts(
        cond, style, 1, Arch.moss, InpaintMode.remove_object, files=files
    )
    assert result.conditioning.positive == "Remove the object.\n\ninpaint prompt"

    cond = ConditioningInput("inpaint prompt", is_editing=True, edit_reference=True)
    result = workflow.prepare_prompts(
        cond, style, 1, Arch.moss, InpaintMode.remove_object, files=files
    )
    assert result.conditioning.positive == "inpaint prompt"


def test_moss_image_edit_reference_cap():
    """MOSS edit references are capped at the 1 MP of the official template, downscale only."""
    models = _moss_models()
    checkpoint = CheckpointInput("MOSS", Arch.moss, rescale_cfg=0)
    cond = workflow.Conditioning(
        workflow.TextPrompt("make it night", ""), workflow.TextPrompt("", ""), edit_reference=True
    )
    w = ComfyWorkflow()
    _model, clip, vae = workflow.load_checkpoint_with_lora(w, checkpoint, models, True)
    image = w.empty_image(Extent(64, 64), 0)
    workflow.encode_prompt(w, cond, clip, vae, None, image, width=2000, height=2000)

    scales = [n for n in w.root.values() if n["class_type"] == "ImageScaleToTotalPixels"]
    assert len(scales) == 1
    assert abs(scales[0]["inputs"]["megapixels"] - 1.0) < 1e-9
    assert scales[0]["inputs"]["resolution_steps"] == 16
    scale_id = next(k for k, n in w.root.items() if n is scales[0])
    tees = [n for n in w.root.values() if n["class_type"] == "TextEncodeMOSSImageEdit"]
    assert len(tees) == 2
    for tee in tees:
        assert tee["inputs"]["images.image_0"] == [scale_id, 0]

    small = ComfyWorkflow()
    _model, clip, vae = workflow.load_checkpoint_with_lora(small, checkpoint, models, True)
    image = small.empty_image(Extent(64, 64), 0)
    workflow.encode_prompt(small, cond, clip, vae, None, image, width=512, height=512)
    assert not any(n["class_type"] == "ImageScaleToTotalPixels" for n in small.root.values())


def _ideogram_models():
    models = ClientModels()
    models.checkpoints = {
        "Ideogram": CheckpointInfo(
            "ideogram_4.6_int8_convrot.safetensors", Arch.ideogram46, FileFormat.diffusion
        )
    }
    models.resources[resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_8b")] = (
        "qwen3vl_8b_int8_convrot.safetensors"
    )
    models.resources[resource_id(ResourceKind.vae, Arch.ideogram46, "default")] = (
        "flux2-vae.safetensors"
    )
    return models


def _ideogram_style():
    style = ensure(Style.load(Styles.default_builtin_folder / "ideogram-4.6.json"))
    style.checkpoints = ["Ideogram"]
    return style


def _create_ideogram_workflow(
    kind: WorkflowKind,
    canvas: Image | Extent | None = None,
    cond: ConditioningInput | None = None,
    edit_reference: bool = False,
):
    files = FileLibrary(FileCollection(), FileCollection())
    models = _ideogram_models()
    style = _ideogram_style()
    cond = cond or ConditioningInput("make it night")
    cond.edit_reference = edit_reference
    prepared = workflow.prepare_prompts(cond, style, default_seed, Arch.ideogram46, files=files)
    i = workflow.prepare(
        kind,
        canvas if canvas is not None else Extent(1024, 1024),
        prepared.conditioning,
        style,
        default_seed,
        models,
        files,
        default_perf,
        loras=prepared.loras,
    )
    return workflow.create(i, models)


def test_ideogram46_t2i_job():
    """The style's sampler preset and cfg-free guidance land on the request as declared."""
    job = workflow.prepare(
        WorkflowKind.generate,
        Extent(1024, 1024),
        ConditioningInput("a fox reading a map"),
        _ideogram_style(),
        seed=7,
        models=_ideogram_models(),
        files=FileLibrary(FileCollection(), FileCollection()),
        perf=PerformanceSettings(),
    )
    sampling = ensure(job.sampling)
    assert sampling.sampler == "euler"
    assert sampling.scheduler == "ideogram46"
    assert sampling.total_steps == 12
    assert abs(sampling.cfg_scale - 1.0) < 1e-9


def test_ideogram46_t2i_workflow():
    """The t2i graph: ideogram4 CLIP type, the 4.6 scheduler profile, BasicGuider, flux2 latent."""
    checkpoint = CheckpointInput("Ideogram", Arch.ideogram46, rescale_cfg=0)
    w = ComfyWorkflow()
    model, clip, vae = workflow.load_checkpoint_with_lora(w, checkpoint, _ideogram_models())
    cond = workflow.Conditioning(workflow.TextPrompt("a fox reading a map", ""), None)
    prompt, _ = workflow.encode_prompt(w, cond, clip, vae, None)
    w.sampler_custom_advanced(
        model,
        prompt,
        w.empty_latent_image(Extent(1024, 1024), Arch.ideogram46),
        Arch.ideogram46,
        sampler="euler",
        scheduler="ideogram46",
        steps=12,
        cfg=1.0,
        extent=Extent(1024, 1024),
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    assert w.root[node_id("UNETLoader")]["inputs"]["unet_name"] == (
        "ideogram_4.6_int8_convrot.safetensors"
    )
    clipl = w.root[node_id("CLIPLoader")]
    assert clipl["inputs"]["clip_name"] == "qwen3vl_8b_int8_convrot.safetensors"
    assert clipl["inputs"]["type"] == "ideogram4"
    assert w.root[node_id("VAELoader")]["inputs"]["vae_name"] == "flux2-vae.safetensors"
    # cfg-free: the official template samples through BasicGuider, never a CFGGuider
    assert not any(n["class_type"] == "CFGGuider" for n in w.root.values())
    basic = w.root[node_id("BasicGuider")]
    assert basic["inputs"]["model"] == [node_id("UNETLoader"), 0]
    sched = w.root[node_id("Ideogram4Scheduler")]
    assert sched["inputs"]["steps"] == 12
    assert sched["inputs"]["width"] == 1024
    assert sched["inputs"]["height"] == 1024
    assert abs(sched["inputs"]["mu"] - 1.25) < 1e-9
    assert abs(sched["inputs"]["std"] - 2.25) < 1e-9
    assert abs(sched["inputs"]["alpha"] - 0.25) < 1e-9
    latent = w.root[node_id("EmptyFlux2LatentImage")]
    assert latent["inputs"]["width"] == 1024
    assert latent["inputs"]["height"] == 1024
    sampling = w.root[node_id("SamplerCustomAdvanced")]
    assert sampling["inputs"]["sigmas"] == [node_id("Ideogram4Scheduler"), 0]
    assert sampling["inputs"]["latent_image"] == [node_id("EmptyFlux2LatentImage"), 0]
    assert not any(n["class_type"] == "LoraLoader" for n in w.root.values())


def test_ideogram46_edit_job():
    """Edit mode keeps the reference request and the cfg-free sampling; no LoRA is involved."""
    job = workflow.prepare(
        WorkflowKind.refine,
        Image.create(Extent(1024, 1024)),
        ConditioningInput("make it night", is_editing=True, edit_reference=True),
        _ideogram_style(),
        seed=7,
        models=_ideogram_models(),
        files=FileLibrary(FileCollection(), FileCollection()),
        perf=PerformanceSettings(),
    )
    sampling = ensure(job.sampling)
    assert sampling.scheduler == "ideogram46"
    assert abs(sampling.cfg_scale - 1.0) < 1e-9
    assert job.conditioning and job.conditioning.edit_reference
    assert ensure(job.models).loras == []


def test_ideogram46_edit_workflow():
    """The edit graph: references floored to the 32 px grid feed ReferenceMultiLatent, whose
    zeroed reference latent is the init latent; snapback restores the original pixels."""
    w = _create_ideogram_workflow(
        WorkflowKind.refine, canvas=Image.create(Extent(1000, 700)), edit_reference=True
    )

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    def all_of(cls):
        return [n for n in w.root.values() if n["class_type"] == cls]

    resize = all_of("ResizeImageMaskNode")
    assert len(resize) == 1
    assert resize[0]["inputs"]["resize_type"] == "stretch to multiple"
    assert resize[0]["inputs"]["resize_type.multiple"] == 32
    assert resize[0]["inputs"]["scale_method"] == "lanczos"
    rml = w.root[node_id("ReferenceMultiLatent")]
    assert rml["inputs"]["resolution"] == "keep resolution"
    assert rml["inputs"]["images.image0"] == [node_id("ResizeImageMaskNode"), 0]
    assert rml["inputs"]["vae"] == [node_id("VAELoader"), 0]
    assert "negative" not in rml["inputs"]
    sampling = w.root[node_id("SamplerCustomAdvanced")]
    # the init latent is the node's zeroed reference latent, never an encoding of the canvas
    assert sampling["inputs"]["latent_image"] == [node_id("ReferenceMultiLatent"), 2]
    assert not all_of("VAEEncode")
    assert w.root[node_id("BasicGuider")]["inputs"]["conditioning"] == [
        node_id("ReferenceMultiLatent"),
        0,
    ]
    # the reference travels as-is and is floored to the grid: 1000x700 -> 992x672
    sched = w.root[node_id("Ideogram4Scheduler")]
    assert sched["inputs"]["width"] == 992
    assert sched["inputs"]["height"] == 672
    snap = w.root[node_id("Ideogram46Snapback")]
    assert snap["inputs"]["image"] == [node_id("VAEDecode"), 0]
    assert snap["inputs"]["reference"] == resize[0]["inputs"]["input"]


def test_ideogram46_t2i_reference_workflow():
    """The t2i graph with <layer:> references: the tokens become image slots and the layer
    images condition through ReferenceMultiLatent, while the init latent stays empty noise."""
    files = FileLibrary(FileCollection(), FileCollection())
    models = _ideogram_models()
    style = _ideogram_style()
    cond = ConditioningInput("The man from <layer:layer1> stands in the snow")
    cond.control = [ControlInput(ControlMode.reference, Image.create(Extent(64, 64)))]
    prepared = workflow.prepare_prompts(
        cond, style, default_seed, Arch.ideogram46, ref_layers={"layer1": 1}, files=files
    )
    assert prepared.conditioning.positive == "The man from image 1 stands in the snow"
    i = workflow.prepare(
        WorkflowKind.generate,
        Extent(1024, 1024),
        prepared.conditioning,
        style,
        default_seed,
        models,
        files,
        default_perf,
    )
    w = workflow.create(i, models)

    def node_id(cls):
        return next(k for k, n in w.root.items() if n["class_type"] == cls)

    def all_of(cls):
        return [n for n in w.root.values() if n["class_type"] == cls]

    resize = all_of("ResizeImageMaskNode")
    assert len(resize) == 1
    assert resize[0]["inputs"]["resize_type.multiple"] == 32
    rml = w.root[node_id("ReferenceMultiLatent")]
    assert rml["inputs"]["resolution"] == "keep resolution"
    assert rml["inputs"]["images.image0"] == [node_id("ResizeImageMaskNode"), 0]
    assert w.root[node_id("BasicGuider")]["inputs"]["conditioning"] == [
        node_id("ReferenceMultiLatent"),
        0,
    ]
    sampling = w.root[node_id("SamplerCustomAdvanced")]
    # t2i keeps the noise init latent; the reference steers through conditioning only
    assert sampling["inputs"]["latent_image"] == [node_id("EmptyFlux2LatentImage"), 0]
    assert not all_of("VAEEncode")
    assert w.root[node_id("Ideogram4Scheduler")]["inputs"]["width"] == 1024


def test_qwen21_turbo_sampling():
    w = ComfyWorkflow()
    model = w.load_diffusion_model("qwen_image_2.1_turbo_int8_convrot.safetensors")
    w.scheduler_sigmas(model, "qwen21_turbo", 8, Arch.qwen2)

    manual = [n for n in w.root.values() if n["class_type"] == "ManualSigmas"]
    assert len(manual) == 1
    assert manual[0]["inputs"]["sigmas"] == (
        "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
    )
    assert not any(n["class_type"] == "BasicScheduler" for n in w.root.values())


@pytest.mark.parametrize("is_live", [False, True])
@pytest.mark.parametrize("strength, start_step", [(1.0, 0), (0.75, 2), (0.5, 4), (0.25, 6)])
def test_fixed_step_sampling(is_live, strength, start_step):
    style = Style(Path("test_style.json"))
    style.sampler = style.live_sampler = "Qwen Image 2.1 Turbo - Euler"
    style.sampler_steps = style.live_sampler_steps = 42

    sampling = workflow.sampling_from_style(style, strength, is_live)
    assert sampling.sampler == "euler"
    assert sampling.scheduler == "qwen21_turbo"
    assert sampling.total_steps == 8
    assert sampling.start_step == start_step


def test_prepare_lora():
    models = ClientModels()
    models.checkpoints = {"CP": CheckpointInfo("CP", Arch.zimage)}
    models.loras = [
        "PINK_UNICORNS.safetensors",
        "MOTHER_OF_PEARL.safetensors",
        "x/FRACTAL.safetensors",
    ]

    files = FileLibrary(FileCollection(), FileCollection())
    fractal = files.loras.add(File.remote("x/FRACTAL.safetensors"))
    files.loras.set_meta(fractal, "lora_strength", 0.55)

    mop = files.loras.add(File.remote("MOTHER_OF_PEARL.safetensors"))
    files.loras.set_meta(mop, "lora_triggers", "crab")
    files.loras.update([File.remote(m) for m in models.loras], FileSource.remote)

    style = Style(Path("default.json"))
    style.checkpoints = ["CP"]
    style.loras.append({"name": "MOTHER_OF_PEARL.safetensors", "strength": 0.33})

    cond = ConditioningInput("test <lora:PINK_UNICORNS:0.77> baloon <lora:x/FRACTAL> space")
    result = workflow.prepare_prompts(cond, style, seed=29, arch=Arch.zimage, files=files)
    assert result.conditioning and result.conditioning.positive == "test  baloon  space crab"
    assert result.loras
    assert LoraInput("PINK_UNICORNS.safetensors", 0.77) in result.loras
    assert LoraInput("x/FRACTAL.safetensors", 0.55) in result.loras

    job = workflow.prepare(
        WorkflowKind.generate,
        Extent(512, 512),
        result.conditioning,
        style,
        seed=29,
        perf=default_perf,
        loras=result.loras,
        models=models,
        files=files,
    )
    assert job.models and job.models.loras
    assert LoraInput("MOTHER_OF_PEARL.safetensors", 0.33) in job.models.loras
    assert LoraInput("PINK_UNICORNS.safetensors", 0.77) in result.loras
    assert LoraInput("x/FRACTAL.safetensors", 0.55) in result.loras


def test_prepare_negative():
    files = FileLibrary(FileCollection(), FileCollection())
    style = Style(Path("default.json"))
    style.checkpoints = []
    style.negative_prompt = "neg-beg {prompt} neg-end"
    style.cfg_scale = 5.0
    style.live_cfg_scale = 1.0
    cond = ConditioningInput("positive prompt")
    cond.negative = "piong"

    result = workflow.prepare_prompts(cond, style, seed=1, arch=Arch.zimage, files=files)
    assert result.conditioning.negative == "neg-beg piong neg-end"
    assert result.metadata["negative_prompt"] == "piong"
    assert result.metadata["negative_prompt_final"] == "neg-beg piong neg-end"

    # CFG=1.0 -> empty negative prompt
    live = workflow.prepare_prompts(cond, style, 1, Arch.zimage, files=files, is_live=True)
    assert live.conditioning.negative == ""
    assert live.metadata["negative_prompt"] == "piong"
    assert live.metadata["negative_prompt_final"] == ""


def test_prepare_wildcards():
    files = FileLibrary(FileCollection(), FileCollection())
    mask = Mask.rectangle(Bounds(0, 0, 10, 10), Bounds(0, 0, 10, 10)).to_image()
    style = Style(Path("default.json"))
    style.checkpoints = []
    style.style_prompt = "style-beg {prompt} style-end"
    style.negative_prompt = "neg-beg {prompt} neg-end"
    cond = ConditioningInput("a {x|y|z} b {100|200|300} c")
    cond.negative = "{711|pret} +"
    cond.regions = [
        RegionInput(mask, Bounds(0, 0, 10, 10), "region {alpha|beta}"),
        RegionInput(mask, Bounds(0, 0, 10, 10), "no wildcards"),
    ]

    result = workflow.prepare_prompts(cond, style, seed=1, arch=Arch.zimage, files=files)

    assert result.conditioning is not None
    assert result.conditioning.positive == "a x b 300 c"
    assert result.metadata["prompt"] == "a {x|y|z} b {100|200|300} c"
    assert result.metadata["prompt_eval"] == "a x b 300 c"
    assert result.metadata["prompt_final"] == "style-beg a x b 300 c style-end"

    assert result.conditioning.negative == "neg-beg 711 + neg-end"
    assert result.metadata["negative_prompt"] == "{711|pret} +"
    assert result.metadata["negative_prompt_eval"] == "711 +"
    assert result.metadata["negative_prompt_final"] == "neg-beg 711 + neg-end"

    assert result.conditioning.regions[0].positive == "region alpha"
    assert result.metadata["regions"][0]["prompt"] == "region {alpha|beta}"
    assert result.metadata["regions"][0]["prompt_eval"] == "region alpha"

    assert result.conditioning.regions[1].positive == "no wildcards"
    assert result.metadata["regions"][1]["prompt"] == "no wildcards"
    assert result.metadata["regions"][1].get("prompt_eval") is None


@pytest.mark.parametrize("arch", [Arch.zimage, Arch.qwen_e_p, Arch.flux3, Arch.ideogram46])
def test_prepare_prompt_layers(arch: Arch):
    files = FileLibrary(FileCollection(), FileCollection())
    mask = Mask.rectangle(Bounds(0, 0, 10, 10), Bounds(0, 0, 10, 10)).to_image()
    style = Style(Path("default.json"))
    style.checkpoints = []
    cond = ConditioningInput("prompt <layer:layer1> for <layer:layer2>")
    cond.edit_reference = arch is Arch.qwen_e_p
    cond.regions = [
        RegionInput(mask, Bounds(0, 0, 10, 10), "region <layer:layer3>"),
        RegionInput(mask, Bounds(0, 0, 10, 10), "region without layer"),
    ]

    base = 0 if arch is Arch.flux3 else 1  # Flux 3 counts reference images from zero
    first_index = base + (1 if cond.edit_reference else 0)
    layers = {"layer1": first_index, "layer2": first_index + 1, "layer3": first_index}
    result = workflow.prepare_prompts(
        cond, style, seed=1, ref_layers=layers, arch=arch, files=files
    )
    assert result.conditioning is not None
    assert result.metadata["prompt"] == "prompt <layer:layer1> for <layer:layer2>"
    assert result.metadata.get("prompt_eval") is None
    if arch is Arch.zimage:
        assert result.conditioning.positive == "prompt  for"
        assert result.metadata["prompt_final"] == f"prompt  for, {style.style_prompt}"
    elif arch is Arch.flux3:
        assert result.conditioning.positive == "prompt <ref_image_0> for <ref_image_1>"
        assert (
            result.metadata["prompt_final"]
            == f"prompt <ref_image_0> for <ref_image_1>, {style.style_prompt}"
        )
    elif arch is Arch.ideogram46:
        assert result.conditioning.positive == "prompt image 1 for image 2"
        assert (
            result.metadata["prompt_final"] == f"prompt image 1 for image 2, {style.style_prompt}"
        )
    else:
        assert result.conditioning.positive == "prompt Picture 2 for Picture 3"
        assert (
            result.metadata["prompt_final"]
            == f"prompt Picture 2 for Picture 3, {style.style_prompt}"
        )


def test_prepare_prompt_instructions():
    files = FileLibrary(FileCollection(), FileCollection())
    style = Style(Path("default.json"))
    style.checkpoints = []
    cond = ConditioningInput("base prompt")
    cond.control = [
        ControlInput(ControlMode.style, Image.create(Extent(4, 4))),
        ControlInput(ControlMode.pose, Image.create(Extent(4, 4))),
    ]
    cond.edit_reference = True

    result = workflow.prepare_prompts(cond, style, seed=1, arch=Arch.flux2_4b, files=files)
    assert result.conditioning is not None
    expected_prompt = "Apply the style from image 2.\nMatch the pose in image 3.\n\nbase prompt"
    assert result.conditioning.positive == expected_prompt


@pytest.mark.parametrize("arch", [Arch.flux2_4b, Arch.flux2_9b])
def test_prepare_prompt_inpaint(arch):
    files = FileLibrary(FileCollection(), FileCollection())
    style = Style(Path("default.json"))
    style.checkpoints = []
    cond = ConditioningInput("inpaint prompt")
    mode = InpaintMode.remove_object if arch is Arch.flux2_4b else InpaintMode.expand

    result = workflow.prepare_prompts(cond, style, 1, arch, mode, files=files)
    assert result.conditioning is not None
    if arch is Arch.flux2_4b:
        expected_prompt = "Remove the object.\n\ninpaint prompt"
    else:
        expected_prompt = "Expand the image to fill the empty canvas.\n\ninpaint prompt"
    assert result.conditioning.positive == expected_prompt
    assert result.conditioning.edit_reference == arch.supports_edit


@pytest.mark.parametrize("extent", [Extent(256, 256), Extent(800, 800), Extent(512, 1024)])
def test_generate(qtapp, client, extent: Extent):
    prompt = ConditioningInput("ship")
    job = create(WorkflowKind.generate, client, canvas=extent, cond=prompt)
    result = run_and_save(qtapp, client, job, f"test_generate_{extent.width}x{extent.height}")
    assert result.extent == extent


def test_generate_qwen21_turbo(qtapp, client):
    extent = Extent(1024, 1024)
    prompt = ConditioningInput("ship")
    job = create(
        WorkflowKind.generate,
        client,
        canvas=extent,
        cond=prompt,
        style=default_style(client, Arch.qwen2),
    )
    result = run_and_save(qtapp, client, job, "test_generate_qwen21_turbo")
    assert result.extent == extent


def test_generate_ideogram(qtapp, client):
    extent = Extent(1024, 1024)
    prompt = ConditioningInput("a fox reading a map, poster style with bold typography")
    job = create(
        WorkflowKind.generate,
        client,
        canvas=extent,
        cond=prompt,
        style=default_style(client, Arch.ideogram46),
    )
    result = run_and_save(qtapp, client, job, "test_generate_ideogram")
    assert result.extent == extent


def test_generate_ideogram_reference(qtapp, client):
    extent = Extent(1024, 1024)
    ref_image = Image.load(image_dir / "face.webp")
    prompt = ConditioningInput("a knight in a snowy field, the face from image 1")
    prompt.control = [ControlInput(ControlMode.reference, ref_image, 1.0)]
    job = create(
        WorkflowKind.generate,
        client,
        canvas=extent,
        cond=prompt,
        style=default_style(client, Arch.ideogram46),
    )
    result = run_and_save(qtapp, client, job, "test_generate_ideogram_reference")
    assert result.extent == extent


def test_generate_flux2_dev(qtapp, client):
    extent = Extent(1024, 1024)
    prompt = ConditioningInput("ship")
    job = create(
        WorkflowKind.generate,
        client,
        canvas=extent,
        cond=prompt,
        style=default_style(client, Arch.flux2_dev),
    )
    result = run_and_save(qtapp, client, job, "test_generate_flux2_dev")
    assert result.extent == extent


def test_generate_minimax_h3(qtapp, client):
    extent = Extent(1024, 1024)
    # MiniMax H3 Image is tuned for natural-language captions (its recipe ships a
    # prompt upsampler); single-word prompts like "ship" produce off-prompt results
    prompt = ConditioningInput("a large cargo ship on the open sea at dusk, photograph")
    job = create(
        WorkflowKind.generate,
        client,
        canvas=extent,
        cond=prompt,
        style=default_style(client, Arch.minimax_h3),
    )
    result = run_and_save(qtapp, client, job, "test_generate_minimax_h3")
    assert result.extent == extent


def test_inpaint(qtapp, client):
    image = Image.load(image_dir / "beach_768x512.webp")
    mask = Mask.rectangle(Bounds(40, 40, 320, 200), Bounds(0, 80, 400, 280))
    cond = ConditioningInput("beach, the sea, cliffs, palm trees")
    inpaint = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, cond, 1.0)
    inpaint.feather = 32
    inpaint.grow = 4 + inpaint.feather // 2
    inpaint.blend = 21
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        style=default_style(client, Arch.zimage),
        cond=cond,
        perf=PerformanceSettings(batch_size=3),  # max 3 images@512x512 -> 2 images@768x512
        inpaint=inpaint,
    )

    async def main():
        results = await receive_images(client, job)
        assert len(results) == 2
        for i, result in enumerate(results):
            image.draw_image(result, mask.bounds.offset)
            image.save(result_dir / f"test_inpaint_{i}_local.png")
            assert result.extent == mask.bounds.extent

    qtapp.run(main())


@pytest.mark.parametrize("sdver", [Arch.zimage, Arch.flux2_4b, Arch.anima])
def test_inpaint_upscale(qtapp, client, sdver):
    image = Image.load(image_dir / "beach_1536x1024.webp")
    mask = Mask.rectangle(Bounds(150, 150, 768, 512), Bounds(150, 50, 1068, 812))
    prompt = ConditioningInput("ship")
    inpaint = detect_inpaint(InpaintMode.add_object, mask.bounds, sdver, prompt, 1.0)
    inpaint.feather = 50
    inpaint.grow = 4 + inpaint.feather // 2
    inpaint.blend = 25
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        style=default_style(client, sdver),
        cond=prompt,
        perf=PerformanceSettings(batch_size=3),
        inpaint=inpaint,
    )

    async def main():
        dump_workflow(job, f"test_inpaint_upscale_{sdver.name}.json", client)
        results = await receive_images(client, job)
        for i, result in enumerate(results):
            image.draw_image(result, mask.bounds.offset)
            image.save(result_dir / f"test_inpaint_upscale_{sdver.name}_{i}_local.png")
            assert result.extent == mask.bounds.extent

    qtapp.run(main())


def test_inpaint_odd_resolution(qtapp, client):
    image = Image.load(image_dir / "beach_768x512.webp")
    image = Image.scale(image, Extent(612, 513))
    mask = Mask.rectangle(Bounds(0, 0, 200, 513), Bounds(0, 0, 350, 513))
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        inpaint=automatic_inpaint(image.extent, mask.bounds),
    )
    result = run_and_save(qtapp, client, job, "test_inpaint_odd_resolution", image, mask)
    assert result.extent == mask.bounds.extent


def test_inpaint_area_conditioning(qtapp, client):
    image = Image.load(image_dir / "lake_1536x1024.webp")
    mask = Mask.load(image_dir / "lake_1536x1024_mask_bottom_right.png")
    prompt = ConditioningInput("(crocodile)")
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        cond=prompt,
        inpaint=detect_inpaint(InpaintMode.add_object, mask.bounds, Arch.zimage, prompt, 1.0),
    )
    run_and_save(qtapp, client, job, "test_inpaint_area_conditioning", image, mask)


def test_inpaint_remove_object(qtapp, client):
    image = Image.load(image_dir / "owls_inpaint.webp")
    mask = Mask.load(image_dir / "owls_mask_remove.webp")
    cond = ConditioningInput("tree branch")
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        cond=cond,
        inpaint=detect_inpaint(InpaintMode.remove_object, mask.bounds, Arch.zimage, cond, 1.0),
    )
    run_and_save(qtapp, client, job, "test_inpaint_remove_object", image, mask)


@pytest.mark.parametrize("setup", ["zimage", "anima", "flux2"])
def test_refine(qtapp, client, setup):
    sdver, extent, strength = {
        "zimage": (Arch.zimage, Extent(768, 508), 0.5),
        "anima": (Arch.anima, Extent(1111, 741), 0.5),
        "flux2": (Arch.flux2_4b, Extent(1111, 741), 1.0),
    }[setup]
    image = Image.load(image_dir / "beach_1536x1024.webp")
    image = Image.scale(image, extent)
    job = create(
        WorkflowKind.refine,
        client,
        canvas=image,
        style=default_style(client, sdver),
        cond=ConditioningInput("painting in the style of Vincent van Gogh"),
        strength=strength,
        perf=PerformanceSettings(batch_size=1, max_pixel_count=2),
    )
    if sdver.supports_edit:
        ensure(job.conditioning).edit_reference = True
    result = run_and_save(qtapp, client, job, f"test_refine_{setup}")
    assert result.extent == extent


@pytest.mark.parametrize("setup", ["zimage_0.4", "zimage_0.6", "anima_0.7", "flux2_0.6"])
def test_refine_region(qtapp, client, setup):
    sdver, strength = {
        "zimage_0.4": (Arch.zimage, 0.4),
        "zimage_0.6": (Arch.zimage, 0.6),
        "anima_0.7": (Arch.anima, 0.7),
        "flux2_0.6": (Arch.flux2_4b, 0.6),
    }[setup]
    image = Image.load(image_dir / "lake_region.webp")
    mask = Mask.load(image_dir / "lake_region_mask.png")
    prompt = ConditioningInput("waterfall")
    params = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, prompt, strength)
    job = create(
        WorkflowKind.refine_region,
        client,
        canvas=image,
        mask=mask,
        style=default_style(client, sdver),
        cond=prompt,
        strength=strength,
        inpaint=params,
    )
    result = run_and_save(qtapp, client, job, f"test_refine_region_{setup}", image, mask)
    assert result.extent == mask.bounds.extent


def test_differential_diffusion(qtapp, client):
    image = Image.scale(Image.load(image_dir / "beach_1536x1024.webp"), Extent(768, 512))
    mask = Mask.load(image_dir / "differential_diffusion_mask.webp")
    prompt = ConditioningInput("barren plain, volcanic wasteland, burned trees")
    params = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, prompt, 0.9)
    job = create(
        WorkflowKind.refine_region,
        client,
        canvas=image,
        mask=mask,
        style=default_style(client, Arch.zimage),
        cond=prompt,
        strength=0.9,
        inpaint=params,
    )
    run_and_save(qtapp, client, job, "test_differential_diffusion", image, mask)


def region_prompt():
    root_text = "a collection of objects on a wooden workbench, evening light, dust motes"
    prompt = ConditioningInput(root_text)
    prompt.regions = [
        RegionInput(
            Mask.load(image_dir / "region_mask_bg.png").to_image(),
            Bounds(0, 0, 1024, 1024),
            "a workbench made of wood, sturdy and well-used",
        ),
        RegionInput(
            Mask.load(image_dir / "region_mask_1.png").to_image(),
            Bounds(320, 220, 350, 580),
            "a chemical bottle, something pink oozing out, flask",
        ),
        RegionInput(
            Mask.load(image_dir / "region_mask_2.png").to_image(),
            Bounds(600, 150, 424, 600),
            "a miniature model of a sailing boat made out of light wood, with red sails",
        ),
        RegionInput(
            Mask.load(image_dir / "region_mask_3.png").to_image(),
            Bounds(0, 250, 355, 700),
            "a gramophone with a large horn, made of brass",
        ),
    ]
    for region in prompt.regions:
        region.positive += " " + root_text
    return prompt


@pytest.mark.parametrize("sdver", [Arch.anima])
def test_regions(qtapp, client, sdver: Arch):
    style = default_style(client, sdver)
    job = create(
        WorkflowKind.generate, client, canvas=Extent(1024, 1024), cond=region_prompt(), style=style
    )
    run_and_save(qtapp, client, job, f"test_regions_{sdver.name}")


@pytest.mark.parametrize("kind", [WorkflowKind.inpaint, WorkflowKind.refine_region])
def test_regions_inpaint(qtapp, client, kind: WorkflowKind):
    image = Image.load(image_dir / "regions_inpaint.webp")
    mask = Mask.load(image_dir / "region_mask_inpaint.png")
    prompt = region_prompt()
    prompt.regions = prompt.regions[:2] + prompt.regions[3:]
    prompt.regions[0].mask = Mask.load(image_dir / "region_mask_bg2.png").to_image()
    params = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, prompt, 1.0)
    strength = 0.7 if kind is WorkflowKind.refine_region else 1.0
    job = create(
        kind, client, canvas=image, mask=mask, cond=prompt, inpaint=params, strength=strength
    )
    run_and_save(qtapp, client, job, f"test_regions_{kind.name}", image, mask)


def test_regions_upscale(qtapp, client: Client):
    job = create(
        WorkflowKind.upscale_tiled,
        client,
        canvas=Image.load(image_dir / "regions_base.webp"),
        cond=region_prompt(),
        strength=0.5,
        upscale=UpscaleInput(client.models.default_upscaler),
        upscale_factor=2,
    )
    run_and_save(qtapp, client, job, "test_regions_upscale")


@pytest.mark.parametrize(
    "op", ["generate", "inpaint", "refine", "refine_region", "inpaint_upscale"]
)
def test_control_scribble(qtapp, client, op):
    scribble_image = Image.load(image_dir / "owls_scribble.webp")
    inpaint_image = Image.load(image_dir / "owls_inpaint.webp")
    mask = Mask.load(image_dir / "owls_mask.png")
    mask.bounds = Bounds(256, 0, 256, 512)
    control = [ControlInput(ControlMode.scribble, scribble_image)]
    prompt = ConditioningInput("owls", control=control)

    args: dict[str, Any]
    if op == "generate":
        args = {"kind": WorkflowKind.generate, "canvas": Extent(512, 512)}
    elif op == "inpaint":
        params = automatic_inpaint(inpaint_image.extent, mask.bounds)
        args = {
            "kind": WorkflowKind.inpaint,
            "canvas": inpaint_image,
            "mask": mask,
            "inpaint": params,
        }
    elif op == "refine":
        args = {"kind": WorkflowKind.refine, "canvas": inpaint_image, "strength": 0.7}
    elif op == "refine_region":
        kind = WorkflowKind.refine_region
        crop_image = Image.crop(inpaint_image, mask.bounds)
        control[0].image = Image.crop(scribble_image, mask.bounds)
        crop_mask = Mask(Bounds(0, 0, 256, 512), mask.image)
        params = automatic_inpaint(crop_image.extent, crop_mask.bounds)
        params.grow = params.feather = 0
        args = {
            "kind": kind,
            "canvas": crop_image,
            "mask": crop_mask,
            "strength": 0.7,
            "inpaint": params,
        }
    else:  # op == "inpaint_upscale":
        control[0].image = Image.scale(scribble_image, Extent(1024, 1024))
        inpaint_image = Image.scale(inpaint_image, Extent(1024, 1024))
        scaled_mask = Image.scale(Image(mask.image), Extent(512, 1024))
        mask = Mask(Bounds(512, 0, 512, 1024), scaled_mask._qimage)
        params = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, prompt, 1.0)
        args = {
            "kind": WorkflowKind.inpaint,
            "canvas": inpaint_image,
            "mask": mask,
            "inpaint": params,
        }

    job = create(client=client, cond=prompt, **args)
    if op in ["inpaint", "refine_region", "inpaint_upscale"]:
        run_and_save(qtapp, client, job, f"test_control_scribble_{op}", inpaint_image, mask)
    else:
        run_and_save(qtapp, client, job, f"test_control_scribble_{op}")


_control_lines_setup = {
    "zimage": (Arch.zimage, ControlMode.soft_edge, 0.7),
    "anima": (Arch.anima, ControlMode.line_art, 1.0),
}


@pytest.mark.parametrize("setup", _control_lines_setup.keys())
def test_control_lines(qtapp, client, setup):
    arch, mode, strength = _control_lines_setup[setup]
    lines_image = Image.load(image_dir / "truck_landscape_lines.webp")
    control = [ControlInput(mode, lines_image, strength)]
    prompt = ConditioningInput("truck in a snowy landscape, tundra", control=control)
    job = create(
        WorkflowKind.generate,
        client,
        canvas=Extent(1024, 1024),
        cond=prompt,
        style=default_style(client, arch),
    )
    run_and_save(qtapp, client, job, f"test_control_lines_{arch.name}")


def test_control_canny_downscale(qtapp, client):
    canny_image = Image.load(image_dir / "shrine_canny.webp")
    control = [ControlInput(ControlMode.canny_edge, canny_image, 1.0)]
    prompt = ConditioningInput("shrine", control=control)
    job = create(WorkflowKind.generate, client, canvas=Extent(999, 999), cond=prompt)
    run_and_save(qtapp, client, job, "test_control_canny_downscale")


@pytest.mark.parametrize("mode", [m for m in ControlMode if m.has_preprocessor])
def test_create_control_image(qtapp, client: Client, mode):
    if mode is ControlMode.hands:
        pytest.skip("No longer supported")

    image_name = f"test_create_control_image_{mode.name}"
    image = Image.load(image_dir / "adobe_stock.jpg")
    job = workflow.prepare_create_control_image(image, mode, default_perf)

    result = run_and_save(qtapp, client, job, image_name)
    reference = Image.load(reference_dir / image_name)
    threshold = 0.015 if mode is ControlMode.pose else 0.005
    assert Image.compare(result, reference) < threshold


def test_create_open_pose_vector(qtapp, client: Client):
    image_name = "test_create_open_pose_vector.svg"
    image = Image.load(image_dir / "adobe_stock.jpg")
    job = workflow.prepare_create_control_image(image, ControlMode.pose, default_perf)

    async def main():
        job_id = None
        async for msg in client.listen():
            if not job_id:
                job_id = await client.enqueue(job)
            if msg.event is ClientEvent.finished and msg.job_id == job_id:
                assert isinstance(msg.result, (dict, list))
                result = Pose.from_open_pose_json(msg.result).to_svg()
                (result_dir / image_name).write_text(result)
                return
            if msg.event is ClientEvent.error and msg.job_id == job_id:
                raise RuntimeError(msg.error)
        assert False, "Connection closed without receiving images"

    qtapp.run(main())


def test_upscale_simple(qtapp, client: Client):
    image = Image.load(image_dir / "beach_768x512.webp")
    job = workflow.prepare_upscale_simple(image, client.models.default_upscaler, 2.0)
    run_and_save(qtapp, client, job, "test_upscale_simple")


@pytest.mark.parametrize("sdver", [Arch.zimage])
def test_upscale_tiled(qtapp, client: Client, sdver):
    image = Image.load(image_dir / "beach_768x512.webp")
    job = create(
        WorkflowKind.upscale_tiled,
        client,
        canvas=image,
        upscale=UpscaleInput(client.models.default_upscaler),
        upscale_factor=2.0,
        style=default_style(client, sdver),
        cond=ConditioningInput("4k uhd", control=[ControlInput(ControlMode.blur, None)]),
        strength=0.5,
    )
    run_and_save(qtapp, client, job, f"test_upscale_tiled_{sdver.name}")


def test_generate_live(qtapp, client):
    scribble = Image.load(image_dir / "owls_scribble.webp")
    job = create(
        WorkflowKind.generate,
        client,
        canvas=Extent(512, 512),
        cond=ConditioningInput("owls", control=[ControlInput(ControlMode.scribble, scribble)]),
        is_live=True,
    )
    run_and_save(qtapp, client, job, "test_generate_live")


def test_refine_live(qtapp, client):
    image = Image.load(image_dir / "pegonia.webp")
    job = create(
        WorkflowKind.refine,
        client,
        style=default_style(client),
        canvas=image,
        cond=ConditioningInput(""),
        strength=0.4,
        is_live=True,
    )
    run_and_save(qtapp, client, job, "test_refine_live")


@pytest.mark.parametrize(
    "arch",
    [
        Arch.flux2_4b,
        Arch.qwen_e_p,
        Arch.flux3,
        Arch.fibo2,
        Arch.boogu,
        Arch.moss,
        Arch.flux2_dev,
        Arch.joyai,
        Arch.minimax_h3,
        Arch.ideogram46,
    ],
)
def test_edit(qtapp, client, arch):
    image = Image.load(image_dir / "flowers.webp")
    style = default_style(client, arch)
    cond = ConditioningInput("turn the image into a minimalistic vector illustration")
    cond.edit_reference = True
    job = create(WorkflowKind.refine, client, style=style, canvas=image, cond=cond)
    run_and_save(qtapp, client, job, f"test_edit_{arch.name}")


@pytest.mark.parametrize("arch", [Arch.flux2_4b, Arch.qwen_e_p])
def test_edit_selection(qtapp, client, arch):
    image = Image.load(image_dir / "flowers.webp")
    mask = Mask.load(image_dir / "flowers_mask.png")
    cond = ConditioningInput("make all flowers have yellow blossoms")
    cond.edit_reference = True
    job = create(
        WorkflowKind.refine_region,
        client,
        style=default_style(client, arch),
        canvas=image,
        cond=cond,
        mask=mask,
        inpaint=automatic_inpaint(image.extent, mask.bounds, arch, cond),
    )
    run_and_save(qtapp, client, job, f"test_edit_selection_{arch.name}")


def test_edit_reference(qtapp, client):
    image = Image.load(image_dir / "flowers.webp")
    ref_image = Image.load(image_dir / "cat.webp")
    style = default_style(client, Arch.flux2_4b)
    cond = ConditioningInput("put the cat in the flower pot")
    cond.control = [ControlInput(ControlMode.reference, ref_image, 1.0)]
    cond.edit_reference = True
    job = create(WorkflowKind.refine, client, style=style, canvas=image, cond=cond)
    run_and_save(qtapp, client, job, "test_edit_reference")


def test_flux2_outpaint_lora(qtapp, client):
    image = Image.load(image_dir / "beach_1536x1024.webp")
    mask = Mask.rectangle(Bounds(0, 0, 400, 1024), Bounds(0, 0, 880, 1024))
    style = default_style(client, Arch.flux2_4b)
    cond = ConditioningInput("")
    cond, _, _md = workflow.prepare_prompts(cond, style, 1, Arch.flux2_4b, InpaintMode.expand)
    inpaint = workflow.detect_inpaint(InpaintMode.expand, mask.bounds, Arch.flux2_4b, cond, 1.0)
    inpaint.grow = 40
    inpaint.feather = 37
    inpaint.blend = 17
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        cond=cond,
        inpaint=inpaint,
        style=style,
    )
    run_and_save(qtapp, client, job, "test_flux2_outpaint_lora", image, mask)


def test_refine_max_pixels(qtapp, client):
    perf_settings = PerformanceSettings(max_pixel_count=1)  # million pixels
    image = Image.load(image_dir / "lake_1536x1024.webp")
    cond = ConditioningInput("watercolor painting on structured paper, aquarelle, stylized")
    job = create(
        WorkflowKind.refine, client, canvas=image, cond=cond, strength=0.6, perf=perf_settings
    )
    run_and_save(qtapp, client, job, "test_refine_max_pixels")


def test_fill_control_max_pixels(qtapp, client):
    perf_settings = PerformanceSettings(max_pixel_count=2)  # million pixels
    image = Image.load(image_dir / "beach_1536x1024.webp")
    image = Image.scale(image, Extent(2304, 1536))
    mask = Mask.load(image_dir / "beach_mask_2304x1536.webp")
    mask.bounds = Bounds(700, 0, 2304 - 700, 1536)
    depth = Image.load(image_dir / "beach_depth_2304x1536.webp")
    prompt = ConditioningInput("beach, the sea, cliffs, palm trees")
    prompt.control = [ControlInput(ControlMode.depth, depth)]
    inpaint = detect_inpaint(InpaintMode.fill, mask.bounds, Arch.zimage, prompt, 1.0)
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        cond=prompt,
        inpaint=inpaint,
        perf=perf_settings,
    )
    run_and_save(qtapp, client, job, "test_fill_control_max_pixels", image, mask)


def test_outpaint_resolution_multiplier(qtapp, client):
    perf_settings = PerformanceSettings(batch_size=1, resolution_multiplier=0.8)
    image = Image.create(Extent(2048, 1024))
    beach = Image.load(image_dir / "beach_1536x1024.webp")
    image.draw_image(beach, (512, 0))
    mask = Mask.load(image_dir / "beach_outpaint_mask.png")
    prompt = ConditioningInput("photo of a beach and jungle, nature photography, tropical")
    params = automatic_inpaint(image.extent, mask.bounds, Arch.zimage, prompt)
    job = create(
        WorkflowKind.inpaint,
        client,
        canvas=image,
        mask=mask,
        cond=prompt,
        inpaint=params,
        perf=perf_settings,
    )
    run_and_save(qtapp, client, job, "test_outpaint_resolution_multiplier", image, mask)


def test_translation(qtapp, client):
    cond = ConditioningInput("rote (kerze) auf einer fensterbank", style="photo", language="de")
    job = create(WorkflowKind.generate, client, canvas=Extent(512, 512), cond=cond)
    run_and_save(qtapp, client, job, "test_translation")


def test_custom_workflow(qtapp, local_client: Client):
    workflow_json = test_dir / "data" / "workflow-custom.json"
    workflow_dict = json.loads(workflow_json.read_text())
    # the fixture was built against a different server; use a consistent set of models
    # from this one - Anima: UNET + Qwen3-0.6B text encoder + Qwen VAE
    models = local_client.models
    first = lambda xs, pat: next((x for x in xs if pat in x), None)
    unet = first(models.checkpoints, "anima")
    te_file = first(models.node_inputs.options("CLIPLoader", "clip_name"), "qwen_3_06b")
    vae_file = first(models.vae, "qwen_image_vae")
    if not (unet and te_file and vae_file):
        pytest.skip("No Anima model set on this server")
    for node in workflow_dict.values():
        match node.get("class_type"):
            case "UNETLoader":
                node["inputs"]["unet_name"] = unet
            case "CLIPLoader":
                node["inputs"]["clip_name"] = te_file
            case "VAELoader":
                node["inputs"]["vae_name"] = vae_file
    workflow_graph = ComfyWorkflow.import_graph(workflow_dict, models.node_inputs)
    params = {
        "1. Prompt": "a painting of a forest",
        "2. Detail/2. Steps": 14,
        "2. Detail/4. CFG": 3.5,
    }
    job = WorkflowInput(
        WorkflowKind.custom,
        images=ImageInput.from_extent(Extent(512, 512)),
        sampling=SamplingInput("custom", "custom", 1, 1000, seed=1234),
        inpaint=InpaintParams(InpaintMode.fill, Bounds(0, 0, 512, 512)),
        custom_workflow=CustomWorkflowInput(workflow_graph.root, params),
    )
    assert job.images is not None
    job.images.initial_image = Image.create(Extent(512, 512))
    run_and_save(qtapp, local_client, job, "test_custom_workflow")


# def test_reproduce(qtapp, client: Client):
#     json_text = """
#     {
#         "images": {
#             "extent": {
#                 "desired": [
#                 3000,
#                 2000
#                 ],
#                 "initial": [
#                 768,
#                 512
#                 ],
#                 "input": [
#                 3000,
#                 2000
#                 ],
#                 "target": [
#                 5760,
#                 3840
#                 ]
#             },
#             "hires_image": 1,
#             "hires_mask": 2,
#             "initial_image": 0
#         },
#         "conditioning": {
#             "control": [
#                 {
#                     "mode": "line_art",
#                     "image": 3,
#                     "range": [
#                         0,
#                         0.8
#                     ]
#                 }
#             ],
#             "negative": "<redacted>",
#             "positive": "<redacted>",
#             "style": "<redacted>"
#         },
#         "inpaint": {
#             "feather": 164,
#             "grow": 164,
#             "mode": "custom",
#             "target_bounds": [
#                 2008,
#                 1152,
#                 3752,
#                 2680
#             ],
#             "use_inpaint_model": true
#         },
#         "models": {
#             "checkpoint": "serenity_v21Safetensors.safetensors",
#             "vae": "Checkpoint Default",
#             "version": "sd15"
#         },
#         "sampling": {
#             "cfg_scale": 7,
#             "sampler": "dpmpp_2m",
#             "scheduler": "karras",
#             "seed": 473470401,
#             "total_steps": 20
#         },
#         "crop_upscale_extent": [
#         2904,
#         2072
#         ],
#         "kind": "inpaint",
#         "nsfw_filter": 0.8
#     }
#     """
#     workflow = json.loads(json_text)
#     initial = Image.create(Extent(768, 512))
#     hires = Image.create(Extent(2904, 2072))
#     mask = Mask.transparent(Bounds(0, 0, 3000, 2000))
#     lineart = Image.create(Extent(3000, 2000))
#     images = ImageCollection([initial, hires, mask.to_image(), lineart])
#     data, offsets = images.to_bytes()
#     workflow["image_data"] = {"bytes": data, "offsets": offsets}
#     input = WorkflowInput.from_dict(workflow)
#     run_and_save(qtapp, client, input, "test_reproduce")
