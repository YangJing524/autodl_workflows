"""Check native node availability and the exact loader dropdown model names."""
import sys
import time

import httpx

try:
    from .graphs import WEIGHTS, name
except ImportError:
    from graphs import WEIGHTS, name


REQUIRED = {
    "BasicGuider", "BasicScheduler", "CLIPLoader", "CLIPTextEncode", "ConditioningZeroOut",
    "CreateVideo", "EmptyLatentImage", "KSampler", "KSamplerSelect", "LoadAudio", "LoadImage",
    "MiniMaxH3ImageToVideo", "MiniMaxH3ReferenceToVideo", "RandomNoise", "SamplerCustomAdvanced",
    "SaveImage", "SaveVideo", "UNETLoader", "VAEDecode", "VAEDecodeAudio", "VAELoader",
}
LOADERS = {"diffusion_models": ("UNETLoader", "unet_name"),
           "text_encoders": ("CLIPLoader", "clip_name"), "vae": ("VAELoader", "vae_name")}


def check(url, wait_seconds=60):
    deadline = time.monotonic() + wait_seconds
    with httpx.Client(base_url=url, timeout=5, trust_env=False) as client:
        while True:
            try:
                response = client.get("/object_info")
                response.raise_for_status()
                info = response.json()
                break
            except (httpx.HTTPError, ValueError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("ComfyUI did not become ready")
                time.sleep(1)
    missing = REQUIRED - info.keys()
    if missing:
        raise RuntimeError("Missing native nodes: " + ", ".join(sorted(missing)))
    for key, (category, _) in WEIGHTS.items():
        loader, input_name = LOADERS[category]
        options = info[loader]["input"]["required"][input_name][0]
        if name(key) not in options:
            raise RuntimeError(f"Model not visible to ComfyUI: {key}")
    required = info["CLIPLoader"]["input"]["required"]["type"][0]
    if not {"krea2", "minimax"}.issubset(required):
        raise RuntimeError("ComfyUI CLIPLoader does not support Krea 2 and MiniMax H3")
    samplers = info["KSamplerSelect"]["input"]["required"]["sampler_name"][0]
    if "res_multistep" not in samplers:
        raise RuntimeError("ComfyUI does not include the official H3 sampler res_multistep")


if __name__ == "__main__":
    check(sys.argv[1])
    print("ComfyUI nodes and all public model links are ready.")
