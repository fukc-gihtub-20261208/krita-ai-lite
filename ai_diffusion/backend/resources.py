from __future__ import annotations

import json
from collections.abc import Sequence
from enum import Enum
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple

# Version identifier for all the resources defined here. This is used as the server version.
# It usually follows the plugin version, but not all new plugin versions also require a server update.
version = "2.0.0"

comfy_url = "https://github.com/comfyanonymous/ComfyUI"
comfy_version = "9e7bef501473f86a55fa6a2a6b8eb651e0f1ceac"


class CustomNode(NamedTuple):
    name: str
    folder: str
    url: str
    version: str
    nodes: Sequence[str]


required_custom_nodes = [
    CustomNode(
        "ControlNet Preprocessors",
        "comfyui_controlnet_aux",
        "https://github.com/Fannovel16/comfyui_controlnet_aux",
        "e8b689a513c3e6b63edc44066560ca5919c0576e",
        ["InpaintPreprocessor", "DepthAnythingV2Preprocessor"],
    ),
    CustomNode(
        "External Tooling Nodes",
        "comfyui-tooling-nodes",
        "https://github.com/Acly/comfyui-tooling-nodes",
        "4d5ee9add6f7775085d868f079a9cdfdcf1382c2",
        ["ETN_LoadImageCache", "ETN_SaveImageCache", "ETN_Translate"],
    ),
    CustomNode(
        "Inpaint Nodes",
        "comfyui-inpaint-nodes",
        "https://github.com/Acly/comfyui-inpaint-nodes",
        "5b7681746fe19e563113d27366ba85236bc1ba5b",
        [
            "INPAINT_LoadFooocusInpaint",
            "INPAINT_ShrinkMask",
            "INPAINT_StabilizeMask",
            "INPAINT_ColorMatch",
        ],
    ),
]

optional_custom_nodes = [
    CustomNode(
        "GGUF",
        "ComfyUI-GGUF",
        "https://github.com/city96/ComfyUI-GGUF",
        "01f8845bf30d89fff293c7bd50187bc59d9d53ea",
        ["UnetLoaderGGUF", "DualCLIPLoaderGGUF"],
    ),
]


class Arch(Enum):
    """Diffusion model architectures."""

    flux2_4b = "Flux 2 Klein 4B"
    flux2_9b = "Flux 2 Klein 9B"
    flux2_dev = "Flux 2 Dev"
    flux3 = "Flux 3 Klein"
    qwen = "Qwen"
    qwen_e = "Qwen Edit"
    qwen_e_p = "Qwen Edit Plus"
    qwen_l = "Qwen Layered"
    qwen2 = "Qwen 2"
    anima = "Anima"
    zimage = "Z-Image"
    ernie = "ERNIE Image"
    krea2 = "Krea 2"
    boogu = "Boogu Image"
    fibo2 = "Fibo 2.0"
    moss = "Moss"
    joyai = "JoyAI Image Edit"
    minimax_h3 = "MiniMax H3 Image"

    auto = "Automatic"
    all = "All"

    @staticmethod
    def from_string(string: str, model_type: str = "eps", filename: str | None = None):
        filename = filename.lower() if filename else ""
        if string == "flux2_4b" or (string == "flux2" and model_type == "klein-4b"):
            return Arch.flux2_4b
        if string == "flux2_9b" or (string == "flux2" and model_type == "klein-9b"):
            return Arch.flux2_9b
        if string == "flux2_dev" or (string == "flux2" and model_type == "dev"):
            return Arch.flux2_dev
        if string == "flux3":
            return Arch.flux3
        if string == "qwen-image" and "edit" in filename:
            if "2509" in filename or "2511" in filename:
                return Arch.qwen_e_p
            else:
                return Arch.qwen_e
        if string == "qwen-image" and "layered" in filename:
            return Arch.qwen_l
        if string == "qwen-image":
            return Arch.qwen
        if string == "qwen-image21":
            return Arch.qwen2
        if string == "anima" or (string == "unknown" and "anima" in filename):
            return Arch.anima
        if string in {"z-image", "zimage"}:
            return Arch.zimage
        if string in {"ernie-image", "ernie_image"}:
            return Arch.ernie
        if string == "krea2":
            return Arch.krea2
        if string in {"boogu", "boogu-image"}:
            return Arch.boogu
        if string == "fibo2":
            return Arch.fibo2
        if string == "moss-image":
            return Arch.moss
        if string == "joyimage":
            return Arch.joyai
        if string in {"minimax-h3-image", "minimax_h3_image"}:
            return Arch.minimax_h3
        return None

    @staticmethod
    def match(a: Arch, b: Arch):
        if a is Arch.all or b is Arch.all:
            return True
        return a is b

    @staticmethod
    def is_compatible(a: Arch, b: Arch):
        return a is b or (a.is_qwen_like and b.is_qwen_like)

    @property
    def has_controlnet_inpaint(self):
        return self in (Arch.zimage, Arch.qwen, Arch.anima)

    @property
    def supports_regions(self):
        return self is Arch.anima

    @property
    def supports_attention_guidance(self):
        return self is Arch.anima

    @property
    def supports_alpha(self):
        return self is Arch.qwen2

    @property
    def is_edit(self):  # edit models make changes to input images
        return self in [Arch.qwen_e, Arch.qwen_e_p, Arch.qwen_l, Arch.joyai]

    @property
    def supports_same_model_edit(self):  # can serve edit mode with the same model
        # requires an edit adapter LoRA, see search_paths for ResourceKind.lora
        return self is Arch.moss

    @property
    def supports_edit(self):  # includes text-to-image models that can also edit
        return (
            self.is_edit
            or self.is_flux2
            or self is Arch.qwen2
            or self is Arch.fibo2
            or self is Arch.boogu
            or self is Arch.minimax_h3
        )

    @property
    def is_flux2(self):
        return self in [Arch.flux2_4b, Arch.flux2_9b, Arch.flux2_dev, Arch.flux3]

    @property
    def is_qwen_like(self):
        return self in [Arch.qwen, Arch.qwen_e, Arch.qwen_e_p, Arch.qwen_l]

    @property
    def text_encoders(self):
        match self:
            case Arch.flux2_4b:
                return ["qwen_3_4b"]
            case Arch.flux2_9b:
                return ["qwen_3_8b"]
            case Arch.flux2_dev:
                return ["mistral_3_small"]
            case Arch.qwen | Arch.qwen_e | Arch.qwen_e_p | Arch.qwen_l:
                return ["qwen"]
            case Arch.qwen2:
                return ["qwen_3vl_8b"]
            case Arch.anima:
                return ["qwen_3_06b"]
            case Arch.zimage:
                return ["qwen_3_4b"]
            case Arch.ernie:
                return ["ministral"]
            case Arch.krea2 | Arch.fibo2:
                return ["qwen_3vl_4b"]
            case Arch.boogu:
                return ["qwen_3vl_8b"]
            case Arch.flux3:
                return ["qwen_3vl_4b"]
            case Arch.moss:
                return ["qwen_35_9b"]
            case Arch.joyai:
                return ["qwen3vl_8b_joyimage"]
            case Arch.minimax_h3:
                return ["qwen3vl_32b_minimax"]
            case _:
                raise ValueError(f"Unsupported architecture: {self}")

    @staticmethod
    def list():
        return [
            Arch.flux2_4b,
            Arch.flux2_9b,
            Arch.flux2_dev,
            Arch.flux3,
            Arch.qwen,
            Arch.qwen_e,
            Arch.qwen_e_p,
            Arch.qwen_l,
            Arch.qwen2,
            Arch.anima,
            Arch.zimage,
            Arch.ernie,
            Arch.krea2,
            Arch.boogu,
            Arch.fibo2,
            Arch.moss,
            Arch.joyai,
            Arch.minimax_h3,
        ]


class ResourceKind(Enum):
    checkpoint = "Diffusion checkpoint"
    text_encoder = "Text Encoder"
    vae = "Image Encoder (VAE)"
    controlnet = "ControlNet"
    lora = "LoRA"
    model_patch = "Model Patch"
    upscaler = "Upscale"
    inpaint = "Inpaint model"
    embedding = "Textual Embedding"
    preprocessor = "Preprocessor"
    node = "custom node"


class UpscalerName(Enum):
    default = "4x_NMKD-Superscale-SP_178000_G.pth"
    quality = "HAT_SRx4_ImageNet-pretrain.pth"
    sharp = "Real_HAT_GAN_sharper.pth"
    fast_2x = "OmniSR_X2_DIV2K.safetensors"
    fast_3x = "OmniSR_X3_DIV2K.safetensors"
    fast_4x = "OmniSR_X4_DIV2K.safetensors"

    @staticmethod
    def fast_x(x: int):
        return UpscalerName.__members__[f"fast_{x}x"]


class ControlMode(Enum):
    reference = 0
    style = 14
    composition = 15
    face = 13
    inpaint = 1
    universal = 16
    scribble = 2
    line_art = 3
    soft_edge = 4
    canny_edge = 5
    depth = 6
    normal = 7
    pose = 8
    segmentation = 9
    blur = 10
    stencil = 11
    hands = 12

    @property
    def is_lines(self):
        return self in [
            ControlMode.scribble,
            ControlMode.line_art,
            ControlMode.soft_edge,
            ControlMode.canny_edge,
        ]

    @property
    def has_preprocessor(self):
        return self.is_control_net and self not in [
            ControlMode.inpaint,
            ControlMode.blur,
            ControlMode.stencil,
            ControlMode.universal,
        ]

    @property
    def is_control_net(self):
        return not self.is_ip_adapter

    @property
    def is_ip_adapter(self):
        return self in [
            ControlMode.reference,
            ControlMode.face,
            ControlMode.style,
            ControlMode.composition,
        ]

    @property
    def is_internal(self):  # don't show in control layer mode dropdown
        return self in [ControlMode.inpaint, ControlMode.universal]

    @property
    def is_part_of_image(self):  # not only used as guidance hint
        return self in [ControlMode.reference, ControlMode.line_art, ControlMode.blur]

    @property
    def is_structural(self):  # strong impact on image composition/structure
        return not (self.is_ip_adapter or self is ControlMode.inpaint)

    @property
    def text(self):
        from ..model import control

        return control.control_mode_text[self]

    def can_substitute_universal(self, arch: Arch):
        """True if this control mode is covered by univeral control-net."""
        if arch is Arch.anima:
            return self in [
                ControlMode.scribble,
                ControlMode.line_art,
                ControlMode.blur,
            ]
        if arch is Arch.qwen:
            return self in [
                ControlMode.scribble,
                ControlMode.line_art,
                ControlMode.soft_edge,
                ControlMode.canny_edge,
                ControlMode.depth,
                ControlMode.normal,
                ControlMode.pose,
                ControlMode.segmentation,
                ControlMode.blur,
                ControlMode.hands,  # same as depth
            ]
        if arch is Arch.zimage:
            return self in [
                ControlMode.inpaint,
                ControlMode.scribble,
                ControlMode.soft_edge,
                ControlMode.canny_edge,
                ControlMode.depth,
                ControlMode.pose,
            ]
        return False

    def can_substitute_instruction(self, arch: Arch):
        """True if this control mode is covered by instruction-following edit models."""
        if arch.is_flux2 or arch is Arch.qwen2 or arch is Arch.fibo2 or arch is Arch.boogu:
            return self in [
                ControlMode.style,
                ControlMode.composition,
                ControlMode.face,
                ControlMode.scribble,
                ControlMode.line_art,
                ControlMode.canny_edge,
                ControlMode.depth,
                ControlMode.pose,
            ]
        return False


def resource_id(kind: ResourceKind, arch: Arch, identifier: ControlMode | UpscalerName | str):
    if isinstance(identifier, Enum):
        identifier = identifier.name
    return f"{kind.name}-{identifier}-{arch.name}"


class ResourceId(NamedTuple):
    kind: ResourceKind
    arch: Arch
    identifier: ControlMode | UpscalerName | str

    @property
    def string(self):
        return resource_id(self.kind, self.arch, self.identifier)

    @property
    def name(self):
        ident = self.identifier.name if isinstance(self.identifier, Enum) else self.identifier
        return f"{self.kind.value} '{ident}' for {self.arch.value}"

    @staticmethod
    def parse(string: str):
        kind, identifier, arch = string.split("-")
        kind = ResourceKind[kind]
        arch = Arch[arch]
        if identifier in ControlMode.__members__:
            identifier = ControlMode[identifier]
        elif kind == ResourceKind.upscaler:
            identifier = UpscalerName[identifier]
        return ResourceId(kind, arch, identifier)


class ModelFile(NamedTuple):
    path: Path
    url: str
    id: ResourceId
    sha256: str | None = None

    @property
    def name(self):
        return self.path.name

    @staticmethod
    def parse(data: dict[str, Any], parent_id: ResourceId):
        id = ResourceId.parse(data.get("id", parent_id.string))
        sha256 = data.get("sha256", None)
        return ModelFile(Path(data["path"]), data["url"], id, sha256)

    def as_dict(self, with_id=True):
        result = {
            "id": self.id.string,
            "path": str(self.path.as_posix()),
            "url": self.url,
        }
        if not with_id:
            del result["id"]
        if self.sha256:
            result["sha256"] = self.sha256
        return result


class ModelResource(NamedTuple):
    name: str
    id: ResourceId
    files: list[ModelFile]
    alternatives: list[Path] | None = None  # for backwards compatibility

    @property
    def filename(self):
        assert len(self.files) == 1
        return self.files[0].name

    @property
    def folder(self):
        return self.files[0].path.parent

    @property
    def url(self):
        assert len(self.files) == 1
        return self.files[0].url

    def exists_in(self, path: Path):
        exact = all((path / file.path).exists() for file in self.files)
        alt = self.alternatives is not None and any((path / f).exists() for f in self.alternatives)
        return exact or alt

    @property
    def kind(self):
        return self.id.kind

    @property
    def arch(self):
        return self.id.arch

    @property
    def file_id(self):
        return self.files[0].url  # unique identifier for the file(s)

    def __hash__(self):
        return hash(self.id)

    def as_dict(self, ids: list[ResourceId] | None = None):
        if ids is None:
            id = self.id.string
        elif len(ids) == 1:
            id = ids[0].string
        else:
            id = [id.string for id in ids]
        result = {
            "id": id,
            "name": self.name,
            "files": [f.as_dict(len(self.files) > 1) for f in self.files],
        }
        if self.alternatives:
            result["alternatives"] = [str(p.as_posix()) for p in self.alternatives]
        return result

    @staticmethod
    def as_list(models: Sequence[ModelResource]):
        result = []
        i = 0
        while i < len(models):
            m = models[i]
            ids = [m.id]
            for j in range(i + 1, len(models)):
                if m.name == models[j].name:
                    ids.append(models[j].id)
                else:
                    break
            result.append(m.as_dict(ids))
            i += len(ids)
        return result

    @staticmethod
    def from_dict(data: dict[str, Any]):
        id_list = data["id"]
        if not isinstance(id_list, list):
            id_list = [id_list]
        for id_str in id_list:
            id = ResourceId.parse(id_str)
            files = [ModelFile.parse(f, id) for f in data["files"]]
            alternatives = [Path(p) for p in data.get("alternatives", [])]
            yield ModelResource(data["name"], id, files, alternatives)

    @staticmethod
    def from_list(data: list[dict[str, Any]]):
        return [m for d in data for m in ModelResource.from_dict(d)]


_models_file = Path(__file__).parent.parent / "presets" / "models.json"
_models_dict = json.loads(_models_file.read_text())

required_models = ModelResource.from_list(_models_dict["required"])
default_checkpoints = ModelResource.from_list(_models_dict["checkpoints"])
upscale_models = ModelResource.from_list(_models_dict["upscale"])
optional_models = ModelResource.from_list(_models_dict["optional"])
prefetch_models = ModelResource.from_list(_models_dict["prefetch"])
deprecated_models = ModelResource.from_list(_models_dict["deprecated"])

all_resources = (
    [n.name for n in required_custom_nodes]
    + [m.id.string for m in required_models]
    + [c.id.string for c in default_checkpoints]
    + [m.id.string for m in upscale_models]
    + [m.id.string for m in optional_models]
)


def all_models(include_deprecated=False):
    result = chain(
        required_models,
        optional_models,
        default_checkpoints,
        upscale_models,
        prefetch_models,
    )
    if include_deprecated:
        result = chain(result, deprecated_models)
    return result


def find_resource(id: ResourceId, include_deprecated=False):
    return next(
        (m for m in all_models(include_deprecated) if any(f.id == id for f in m.files)), None
    )


def get_resource(id: ResourceId, include_deprecated=False):
    if resource := find_resource(id, include_deprecated):
        return resource
    raise ValueError(f"Resource {id.string} not found")


def search_path(kind: ResourceKind, arch: Arch, identifier: ControlMode | UpscalerName | str):
    return search_paths.get(resource_id(kind, arch, identifier), None)


def is_required(kind: ResourceKind, arch: Arch, identifier: ControlMode | UpscalerName | str):
    return ResourceId(kind, arch, identifier) in required_resource_ids


# fmt: off
search_paths: dict[str, list[str]] = {
    resource_id(ResourceKind.controlnet, Arch.qwen, ControlMode.inpaint): ["qwen-image-instantx-controlnet-inpainting"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.inpaint): ["anima-lllite-inpainting-v2", "anima*lllite*inpaint"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.universal): ["anima*lllite*any"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.segmentation): ["anima-lllite-region-cn", "anima*lllite*region"],
    resource_id(ResourceKind.controlnet, Arch.qwen, ControlMode.universal): ["qwen-image-instantx-controlnet-union"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.scribble): ["anima*lllite*scribble"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.line_art): ["anima*lllite*lineart", "anima*lllite*line_art"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.depth): ["anima*lllite*depth"],
    resource_id(ResourceKind.controlnet, Arch.anima, ControlMode.pose): ["anima*lllite*pose", "anima*lllite*openpose"],
    resource_id(ResourceKind.lora, Arch.moss, "edit"): [
        "Moss-Image-Edit/adapter_model",
        "moss-image-edit",
        "moss_image_edit",
    ],
    resource_id(ResourceKind.lora, Arch.anima, "turbo"): ["anima-turbo-lora"],
    resource_id(ResourceKind.lora, Arch.flux2_dev, "turbo"): ["Flux_2-Turbo-LoRA", "flux-2-turbo"],
    resource_id(ResourceKind.lora, Arch.flux2_4b, ControlMode.inpaint): ["flux-2-klein-4B-outpaint-lora", "4b-outpaint-lora", "LyNiaZ53Tudg0J6sT8Xbx"],
    resource_id(ResourceKind.model_patch, Arch.zimage, ControlMode.universal): ["z-image-turbo-fun-controlnet-union-2.1", "z-image-turbo-fun-controlnet-union"],
    resource_id(ResourceKind.model_patch, Arch.zimage, ControlMode.blur): ["z-image-turbo-fun-controlnet-tile-2.1", "z-image-turbo-fun-controlnet-tile"],
    resource_id(ResourceKind.upscaler, Arch.all, UpscalerName.default): [UpscalerName.default.value],
    resource_id(ResourceKind.upscaler, Arch.all, UpscalerName.fast_2x): [UpscalerName.fast_2x.value],
    resource_id(ResourceKind.upscaler, Arch.all, UpscalerName.fast_3x): [UpscalerName.fast_3x.value],
    resource_id(ResourceKind.upscaler, Arch.all, UpscalerName.fast_4x): [UpscalerName.fast_4x.value],
    resource_id(ResourceKind.inpaint, Arch.all, "default"): ["MAT_Places512_G_fp16", "Places_512_FullData_G", "big-lama.pt"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen"): ["qwen_2.5_vl_7b", "qwen2.5-vl-7b", "qwen_2", "qwen-2", "qwen"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3_4b"): ["qwen_3_4b", "qwen3-4b", "qwen3_4b", "qwen_3", "qwen-3"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3_8b"): ["qwen_3_8b", "qwen3-8b", "qwen3_8b"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3_06b"): ["qwen_3_06b", "qwen3-06b", "qwen3_06b"],
    resource_id(ResourceKind.text_encoder, Arch.all, "ministral"): ["ministral-3-3b", "ministral"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_4b"): ["qwen3vl_4b", "qwen_3vl_4b", "qwen3-vl-4b"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_3vl_8b"): ["qwen3vl_8b", "qwen_3vl_8b", "qwen3-vl-8b"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen_35_9b"): ["qwen35_9b", "qwen3.5_9b", "qwen3.5-9b", "qwen35-9b"],
    resource_id(ResourceKind.text_encoder, Arch.all, "mistral_3_small"): ["mistral_3_small", "mistral3_small", "mistral-3"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen3vl_8b_joyimage"): ["qwen3vl_8b_joyimage", "joyimage"],
    resource_id(ResourceKind.text_encoder, Arch.all, "qwen3vl_32b_minimax"): ["qwen3vl_32b_minimax"],
    resource_id(ResourceKind.vae, Arch.flux2_4b, "default"): ["flux2"],
    resource_id(ResourceKind.vae, Arch.flux2_9b, "default"): ["full_encoder_small_decoder", "flux2"],
    resource_id(ResourceKind.vae, Arch.flux2_dev, "default"): ["full_encoder_small_decoder", "flux2"],
    resource_id(ResourceKind.vae, Arch.flux3, "default"): ["flux2"],
    resource_id(ResourceKind.vae, Arch.qwen, "default"): ["qwen"],
    resource_id(ResourceKind.vae, Arch.qwen_e, "default"): ["qwen"],
    resource_id(ResourceKind.vae, Arch.qwen_e_p, "default"): ["qwen"],
    resource_id(ResourceKind.vae, Arch.qwen_l, "default"): ["qwen_image_layered_vae"],
    resource_id(ResourceKind.vae, Arch.qwen2, "default"): ["qwen_image_2.1_vae"],
    resource_id(ResourceKind.vae, Arch.anima, "default"): ["qwen_image"],
    resource_id(ResourceKind.vae, Arch.zimage, "default"): ["z-image", "flux-", "flux_", "flux/", "flux1", "ae.s"],
    resource_id(ResourceKind.vae, Arch.ernie, "default"): ["flux2"],
    resource_id(ResourceKind.vae, Arch.krea2, "default"): ["qwen_image"],
    resource_id(ResourceKind.vae, Arch.boogu, "default"): ["ae.s", "flux-", "flux_", "flux/", "flux1"],
    resource_id(ResourceKind.vae, Arch.fibo2, "default"): ["flux2"],
    resource_id(ResourceKind.vae, Arch.moss, "default"): ["flux2-vae_small", "flux2"],
    resource_id(ResourceKind.vae, Arch.joyai, "default"): ["wan_2.1", "wan2.1", "wan2-1"],
    resource_id(ResourceKind.vae, Arch.minimax_h3, "default"): ["minimax_h3_image_vae", "minimax_h3"],
}
# fmt: on

required_resource_ids = {
    ResourceId(ResourceKind.text_encoder, Arch.qwen, "qwen"),
    ResourceId(ResourceKind.text_encoder, Arch.qwen_e, "qwen"),
    ResourceId(ResourceKind.text_encoder, Arch.qwen_e_p, "qwen"),
    ResourceId(ResourceKind.text_encoder, Arch.qwen2, "qwen_3vl_8b"),
    ResourceId(ResourceKind.text_encoder, Arch.anima, "qwen_3_06b"),
    ResourceId(ResourceKind.text_encoder, Arch.zimage, "qwen_3_4b"),
    ResourceId(ResourceKind.text_encoder, Arch.flux2_4b, "qwen_3_4b"),
    ResourceId(ResourceKind.text_encoder, Arch.flux2_9b, "qwen_3_8b"),
    ResourceId(ResourceKind.text_encoder, Arch.flux2_dev, "mistral_3_small"),
    ResourceId(ResourceKind.vae, Arch.flux2_dev, "default"),
    ResourceId(ResourceKind.upscaler, Arch.all, UpscalerName.default),
    ResourceId(ResourceKind.upscaler, Arch.all, UpscalerName.fast_2x),
    ResourceId(ResourceKind.inpaint, Arch.all, "default"),
    ResourceId(ResourceKind.vae, Arch.qwen, "default"),
    ResourceId(ResourceKind.vae, Arch.qwen_e, "default"),
    ResourceId(ResourceKind.vae, Arch.qwen_e_p, "default"),
    ResourceId(ResourceKind.vae, Arch.qwen2, "default"),
    ResourceId(ResourceKind.vae, Arch.anima, "default"),
    ResourceId(ResourceKind.vae, Arch.zimage, "default"),
    ResourceId(ResourceKind.vae, Arch.flux2_4b, "default"),
    ResourceId(ResourceKind.vae, Arch.flux2_9b, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.flux3, "qwen_3vl_4b"),
    ResourceId(ResourceKind.vae, Arch.flux3, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.ernie, "ministral"),
    ResourceId(ResourceKind.vae, Arch.ernie, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.krea2, "qwen_3vl_4b"),
    ResourceId(ResourceKind.vae, Arch.krea2, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.boogu, "qwen_3vl_8b"),
    ResourceId(ResourceKind.vae, Arch.boogu, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.fibo2, "qwen_3vl_4b"),
    ResourceId(ResourceKind.vae, Arch.fibo2, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.moss, "qwen_35_9b"),
    ResourceId(ResourceKind.vae, Arch.moss, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.joyai, "qwen3vl_8b_joyimage"),
    ResourceId(ResourceKind.vae, Arch.joyai, "default"),
    ResourceId(ResourceKind.text_encoder, Arch.minimax_h3, "qwen3vl_32b_minimax"),
    ResourceId(ResourceKind.vae, Arch.minimax_h3, "default"),
}

recommended_resource_ids = [
    ResourceId(ResourceKind.model_patch, Arch.zimage, ControlMode.universal),
    ResourceId(ResourceKind.model_patch, Arch.zimage, ControlMode.blur),
]
recommended_models = [get_resource(rid) for rid in recommended_resource_ids]
