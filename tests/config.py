from pathlib import Path

from ai_lite.backend.resources import Arch

test_dir = Path(__file__).parent
root_dir = test_dir.parent
data_dir = test_dir / "data"
image_dir = test_dir / "images"
result_dir = test_dir / "results"
reference_dir = test_dir / "references"
benchmark_dir = test_dir / "benchmark"

default_checkpoint = {
    Arch.flux2_4b: "flux-2-klein-4b.safetensors",
    Arch.flux2_9b: "flux-2-klein-9b.safetensors",
    Arch.flux2_dev: "flux2-dev_i8.safetensors",
    Arch.flux3: "flux3-image-klein-int8-convrot.safetensors",
    Arch.qwen_e_p: "qwen_image_edit_2511_fp8mixed.safetensors",
    Arch.fibo2: "fibo2_edit_turbo_int8_convrot.safetensors",
    Arch.boogu: "boogu_image_edit_turbo_hotfix_1k_20260708_int8_convrot.safetensors",
    Arch.moss: "moss_image_sft_int8_convrot.safetensors",
    Arch.joyai: "joyai_image_edit_int8_convrot.safetensors",
    Arch.minimax_h3: "minimax_h3_image_pruned_int8_convrot.safetensors",
    Arch.ideogram46: "ideogram_4.6_int8_convrot.safetensors",
    Arch.qwen2: "qwen_image_2.1_turbo_int8_convrot.safetensors",
    Arch.zimage: "z_image_turbo_fp8_e4m3fn.safetensors",
    Arch.anima: "anima-base-v1.0.safetensors",
}
