"""One private-graph API for AutoDL image and video generation."""
import hmac
import io
import json
import os
import threading
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .graphs import video_frames, video_mode
from .storage import QueueFull, Store
from .vault import load_rules
from .worker import Worker


UPLOAD_LIMIT = 20 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 16_000_000


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VisualStyle(StrictModel):
    palette: str = Field(min_length=4, max_length=320)
    lighting: str = Field(min_length=4, max_length=320)
    optics: str = Field(min_length=4, max_length=320)
    materials: str = Field(min_length=4, max_length=320)
    texture: str = Field(min_length=4, max_length=320)


class StyleRequest(StrictModel):
    brief: str = Field(default="", max_length=32_000)
    style: Optional[VisualStyle] = None


class RenderRequest(StrictModel):
    prompt: str = Field(min_length=1, max_length=24_000)
    seed: Optional[int] = Field(default=None, ge=0, le=2 ** 53 - 1)


class ImageRequest(RenderRequest):
    style_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    asset_type: Literal["character", "scene", "prop"] = "character"
    size: Literal["portrait", "square", "landscape"] = "portrait"


class VideoRequest(RenderRequest):
    style_id: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    duration: int = Field(default=5, ge=5, le=15)
    resolution: Literal["480p", "576p", "768p"] = "576p"
    aspect: Literal["portrait", "landscape"] = "portrait"
    reference_images: List[UUID] = Field(default_factory=list, max_length=9)
    reference_audio: List[UUID] = Field(default_factory=list, max_length=3)
    first_frame: Optional[UUID] = None
    last_frame: Optional[UUID] = None


def direct_style(brief, rules):
    url = os.getenv("DRAMA_STYLE_URL", "").rstrip("/")
    key = os.getenv("DRAMA_STYLE_KEY", "")
    model = os.getenv("DRAMA_STYLE_MODEL", "")
    if not (url and key and model):
        raise HTTPException(503, "故事定调服务未配置，请提交已定稿风格或使用内置风格。")
    host = urlsplit(url)
    if not host.hostname or not (host.scheme == "https" or
                                 (host.scheme == "http" and host.hostname in ("127.0.0.1", "localhost", "::1"))):
        raise HTTPException(503, "定调服务地址无效。")
    path = url if url.endswith("/chat/completions") else url + "/chat/completions"
    try:
        response = httpx.post(path, headers={"Authorization": "Bearer " + key}, timeout=45, json={
            "model": model,
            "messages": [{"role": "system", "content": rules["style_director"]},
                         {"role": "user", "content": json.dumps({"story_brief": brief}, ensure_ascii=False)}],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        })
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return VisualStyle.model_validate_json(content)
    except (httpx.HTTPError, KeyError, IndexError, ValidationError, TypeError, ValueError):
        raise HTTPException(502, "定调服务未返回有效的风格卡。")


def store_upload(content, directory, file_id):
    if content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(content), "rb") as sound:
                rate = sound.getframerate()
                frames = sound.getnframes()
                if rate < 8000 or rate > 96000 or sound.getnchannels() not in (1, 2) or not 1 <= frames / rate <= 15:
                    raise ValueError
                if len(sound.readframes(frames)) != frames * sound.getnchannels() * sound.getsampwidth():
                    raise ValueError
        except (wave.Error, ValueError, EOFError):
            raise HTTPException(422, "参考音频须为 1 至 15 秒的 PCM WAV。")
        (directory / (file_id + ".wav")).write_bytes(content)
        return "audio"
    try:
        with Image.open(io.BytesIO(content)) as picture:
            if picture.format not in ("PNG", "JPEG", "WEBP") or getattr(picture, "is_animated", False):
                raise ValueError
            image = ImageOps.exif_transpose(picture).convert("RGB")
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            image.info.clear()
            image.save(directory / (file_id + ".png"))
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "请上传 JPEG、PNG、WebP 图片或 PCM WAV。")
    return "image"


def create_app(settings=None, *, start_worker=True):
    config = settings if settings is not None else os.environ

    @asynccontextmanager
    async def lifespan(app):
        token = config.get("DRAMA_API_TOKEN", "")
        if len(token) < 32:
            raise RuntimeError("Set a private DRAMA_API_TOKEN of at least 32 characters.")
        app.state.token = token.encode()
        state = Path(config["DRAMA_STATE_DIR"]).resolve()
        state.mkdir(parents=True, exist_ok=True)
        app.state.uploads = Path(config["DRAMA_COMFY_INPUT"]).resolve() / "short_drama_refs"
        app.state.uploads.mkdir(parents=True, exist_ok=True)
        app.state.exports = state / "exports"
        app.state.exports.mkdir(exist_ok=True)
        app.state.store = Store(state / "workflow.sqlite")
        app.state.rules = load_rules(config["DRAMA_RULES_FILE"], config["DRAMA_RULES_KEY_FILE"])
        stop = threading.Event()
        worker = None
        if start_worker:
            # A single process owns the queue; production launchers use one
            # Uvicorn worker so ComfyUI gets only one active GPU job at a time.
            backend = config.get("DRAMA_COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
            worker = threading.Thread(
                target=Worker(app.state.store, backend, Path(config["DRAMA_COMFY_OUTPUT"]),
                              app.state.exports, app.state.rules, stop).run, daemon=True)
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if worker:
                worker.join(timeout=12)

    app = FastAPI(title="短剧图像与视频", version="1.0", lifespan=lifespan)

    @app.middleware("http")
    async def body_limit(request, call_next):
        if request.method == "POST":
            try:
                limit = UPLOAD_LIMIT + 65536 if request.url.path == "/v1/uploads" else 256 * 1024
                size = int(request.headers.get("Content-Length", "-1"))
            except ValueError:
                size = -1
            if not 0 <= size <= limit:
                return JSONResponse({"detail": "请求体过大或缺少有效长度。"}, 413)
        return await call_next(request)

    def authorize(authorization: str = Header(default="")):
        prefix, _, token = authorization.partition(" ")
        if prefix.lower() != "bearer" or not hmac.compare_digest(token.encode(), app.state.token):
            raise HTTPException(401, "请使用有效的 API 密钥。", headers={"WWW-Authenticate": "Bearer"})

    protected = [Depends(authorize)]

    @app.get("/healthz")
    def health():
        return {"status": "ready"}

    @app.post("/v1/styles", status_code=201, dependencies=protected)
    def create_style(request: StyleRequest):
        rules = app.state.rules
        if request.style and request.brief:
            raise HTTPException(422, "请选择提交风格卡或由故事简介定调。")
        style = request.style
        if style is None:
            style = direct_style(request.brief, rules) if request.brief else VisualStyle(**rules["default_style"])
        data = style.model_dump()
        style_id = app.state.store.save_style(data)
        return {"style_id": style_id, "style": data}

    @app.get("/v1/styles/{style_id}", dependencies=protected)
    def get_style(style_id: str):
        style = app.state.store.style(style_id)
        if style is None:
            raise HTTPException(404, "风格卡不存在。")
        return {"style_id": style_id, "style": style}

    @app.post("/v1/uploads", status_code=201, dependencies=protected)
    def upload(file: UploadFile = File(...)):
        contents = file.file.read(UPLOAD_LIMIT + 1)
        if not contents or len(contents) > UPLOAD_LIMIT:
            raise HTTPException(413, "参考素材上限 20 MiB。")
        file_id = uuid4().hex
        kind = store_upload(contents, app.state.uploads, file_id)
        return {"asset_id": str(UUID(hex=file_id)), "type": kind}

    def reference(asset, extension):
        if asset is None:
            return None
        basename = asset.hex + extension
        if not (app.state.uploads / basename).is_file():
            raise HTTPException(422, "引用素材不存在或类型不匹配。")
        return "short_drama_refs/" + basename

    def queue(kind, data, key):
        style_id = data.get("style_id")
        key = (key or "").strip() or None
        if style_id and app.state.store.style(style_id) is None:
            raise HTTPException(422, "请先创建并锁定风格卡。")
        try:
            job_id = app.state.store.enqueue(kind, data, key)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        except QueueFull:
            raise HTTPException(429, "待处理队列已满。")
        return {"task_id": job_id, "status_url": "/v1/tasks/" + job_id}

    @app.post("/v1/images", status_code=202, dependencies=protected)
    def images(request: ImageRequest, idempotency_key: Optional[str] = Header(default=None, max_length=128)):
        return queue("image", request.model_dump(), idempotency_key)

    @app.post("/v1/videos", status_code=202, dependencies=protected)
    def videos(request: VideoRequest, idempotency_key: Optional[str] = Header(default=None, max_length=128)):
        data = request.model_dump()
        data["reference_images"] = [reference(asset, ".png") for asset in request.reference_images]
        data["reference_audio"] = [reference(asset, ".wav") for asset in request.reference_audio]
        data["first_frame"] = reference(request.first_frame, ".png")
        data["last_frame"] = reference(request.last_frame, ".png")
        try:
            video_mode(data)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {**queue("video", data, idempotency_key), "native_frames": video_frames(request.duration), "fps": 24}

    def task_row(task_id):
        row = app.state.store.get(task_id.hex)
        if row is None:
            raise HTTPException(404, "任务不存在。")
        return row

    @app.get("/v1/tasks/{task_id}", dependencies=protected)
    def status(task_id: UUID):
        row = task_row(task_id)
        return {"task_id": row["id"], "status": row["state"], "error": row["error"],
                "seed": json.loads(row["data"])["seed"],
                "result_url": "/v1/tasks/" + row["id"] + "/result" if row["result"] else None}

    @app.get("/v1/tasks/{task_id}/result", dependencies=protected)
    def result(task_id: UUID):
        row = task_row(task_id)
        if not row["result"]:
            raise HTTPException(409, "任务没有可下载结果。")
        path = app.state.exports / row["result"]
        if not path.is_file():
            raise HTTPException(404, "结果文件不存在。")
        return FileResponse(path, media_type="image/png" if row["kind"] == "image" else "video/mp4",
                            filename=path.name)

    return app


app = create_app()
