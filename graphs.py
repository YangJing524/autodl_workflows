"""Build API graphs with native ComfyUI nodes and fixed, typed inputs."""
import re


WEIGHTS = {
    "image_model": ("diffusion_models", "krea2_turbo_fp8_scaled.safetensors"),
    "image_text": ("text_encoders", "qwen3vl_4b_fp8_scaled.safetensors"),
    "image_vae": ("vae", "qwen_image_vae.safetensors"),
    "h3_ref_model": ("diffusion_models", "minimax_h3_ref2va_pruned_int8_convrot.safetensors"),
    "h3_frame_model": ("diffusion_models", "minimax_h3_fl2va_pruned_int8_convrot.safetensors"),
    "h3_text": ("text_encoders", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"),
    "h3_video_vae": ("vae", "minimax_h3_video_vae_int8_convrot.safetensors"),
    "h3_audio_vae": ("vae", "minimax_h3_audio_vae_fp32.safetensors"),
}
VIDEO_SIZES = {"480p": (480, 832), "576p": (576, 1024), "768p": (768, 1344)}
IMAGE_SIZES = {"portrait": (768, 1344), "square": (1024, 1024), "landscape": (1344, 768)}
REFERENCE_LABEL = re.compile(r"<\s*(Picture|Audio|Video)\s+(\d+)\s*>", re.I)


def name(weight_id):
    return "short_drama_shared/" + WEIGHTS[weight_id][1]


def node(class_type, **inputs):
    return {"class_type": class_type, "inputs": inputs}


def finish_style(style):
    return "Locked visual direction. " + "; ".join(
        f"{key}: {style[key]}" for key in ("palette", "lighting", "optics", "materials", "texture"))


def image_graph(data, style, rules, prefix):
    width, height = IMAGE_SIZES[data["size"]]
    prompt = "\n\n".join((finish_style(style),
                          "The locked lighting, palette and texture hold even if the subject brief suggests another look.",
                          rules["image_finish"],
                          rules["image_purpose"][data["asset_type"]], data["prompt"]))
    return {
        "1": node("UNETLoader", unet_name=name("image_model"), weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=name("image_text"), type="krea2", device="default"),
        "3": node("VAELoader", vae_name=name("image_vae")),
        "4": node("CLIPTextEncode", clip=["2", 0], text=prompt),
        "5": node("ConditioningZeroOut", conditioning=["4", 0]),
        "6": node("EmptyLatentImage", width=width, height=height, batch_size=1),
        "7": node("KSampler", model=["1", 0], positive=["4", 0], negative=["5", 0], latent_image=["6", 0],
                  seed=data["seed"], denoise=1.0, **rules["image_sampling"]),
        "8": node("VAEDecode", samples=["7", 0], vae=["3", 0]),
        "9": node("SaveImage", images=["8", 0], filename_prefix=prefix),
    }, "9"


def video_frames(seconds):
    length = max(5, round(seconds * 24))
    return length + (5 - length % 17) % 17


def video_mode(data):
    images, audios = data["reference_images"], data["reference_audio"]
    first, last = data.get("first_frame"), data.get("last_frame")
    if (images or audios) and (first or last):
        raise ValueError("参考生视频与首尾帧模式请分别提交。")
    count = {"picture": len(images) if images else int(bool(first)) + int(bool(last)),
             "audio": len(audios), "video": 0}
    for kind, index in REFERENCE_LABEL.findall(data["prompt"]):
        if not 1 <= int(index) <= count[kind.lower()]:
            raise ValueError(f"引用 <{kind} {index}> 没有对应的素材。")
    return "ref2va" if images or audios else "fl2va"


def video_graph(data, style, rules, prefix):
    mode = video_mode(data)
    width, height = VIDEO_SIZES[data["resolution"]]
    if data["aspect"] == "landscape":
        width, height = height, width
    sampling = rules["video_sampling"]
    prompt = "\n\n".join(bit for bit in (
        data["prompt"], finish_style(style) if style else "", rules["video_finish"]) if bit)
    cond = dict(clip=["2", 0], vae=["3", 0], prompt=prompt, width=width, height=height,
                length=video_frames(data["duration"]))
    model = "h3_ref_model" if mode == "ref2va" else "h3_frame_model"
    graph = {
        "1": node("UNETLoader", unet_name=name(model), weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=name("h3_text"), type="minimax", device="default"),
        "3": node("VAELoader", vae_name=name("h3_video_vae")),
        "4": node("VAELoader", vae_name=name("h3_audio_vae")),
        "6": node("RandomNoise", noise_seed=data["seed"]),
        "7": node("KSamplerSelect", sampler_name=sampling["sampler_name"]),
        "8": node("BasicGuider", model=["1", 0], conditioning=["5", 0]),
        "9": node("BasicScheduler", model=["1", 0], scheduler=sampling["scheduler"],
                  steps=sampling["steps"], denoise=1.0),
        "10": node("SamplerCustomAdvanced", noise=["6", 0], guider=["8", 0], sampler=["7", 0],
                   sigmas=["9", 0], latent_image=["5", 1]),
        "11": node("VAEDecode", samples=["10", 0], vae=["3", 0]),
        "12": node("VAEDecodeAudio", samples=["10", 0], vae=["4", 0]),
        "13": node("CreateVideo", images=["11", 0], audio=["12", 0], fps=24.0, bit_depth=8),
        "14": node("SaveVideo", video=["13", 0], filename_prefix=prefix, format="mp4", codec="h264"),
    }
    if mode == "ref2va":
        cond.update(audio_vae=["4", 0], ref_image_size=sampling["ref_image_size"])
        for index, path in enumerate(data["reference_images"]):
            loader = str(20 + index)
            graph[loader] = node("LoadImage", image=path)
            cond[f"ref_images.ref_image_{index}"] = [loader, 0]
        for index, path in enumerate(data["reference_audio"]):
            loader = str(30 + index)
            graph[loader] = node("LoadAudio", audio=path)
            cond[f"ref_audios.ref_audio_{index}"] = [loader, 0]
        graph["5"] = node("MiniMaxH3ReferenceToVideo", **cond)
    else:
        for loader, field in (("20", "first_frame"), ("21", "last_frame")):
            if data.get(field):
                graph[loader] = node("LoadImage", image=data[field])
                cond[field] = [loader, 0]
        graph["5"] = node("MiniMaxH3ImageToVideo", **cond)
    return graph, "14"
