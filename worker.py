"""Submit known graphs to private ComfyUI, resume polling, export clean media."""
import json
import logging
import subprocess
from time import time

import httpx
from PIL import Image

from .graphs import image_graph, video_graph

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, store, root, comfy_output, exports, rules, stop):
        self.store = store
        self.root = root
        self.comfy_output = comfy_output.resolve()
        self.exports = exports
        self.rules = rules
        self.stop = stop

    def run(self):
        self.store.recover()
        with httpx.Client(base_url=self.root, timeout=10, trust_env=False) as client:
            while not self.stop.is_set():
                try:
                    job = self.store.next()
                    if job:
                        self.process(client, job)
                except Exception as exc:
                    # Never log an upstream response or prompt graph.
                    log.warning("Workflow queue processing failed (%s)", type(exc).__name__)
                self.stop.wait(1)

    def process(self, client, job):
        job_id = job["id"]
        data = json.loads(job["data"])
        style = self.store.style(data["style_id"]) if data.get("style_id") else None
        if job["state"] == "queued":
            prefix = f"short_drama_private/{job_id}/result"
            try:
                build = image_graph if job["kind"] == "image" else video_graph
                graph, _ = build(data, style, self.rules, prefix)
            except (ValueError, KeyError, TypeError):
                self.store.finish(job_id, "failed", error="工作流输入校验失败。")
                return
            try:
                response = client.post("/prompt", json={"prompt": graph, "client_id": job_id})
                if response.is_client_error:
                    self.store.finish(job_id, "failed", error="推理服务拒绝了工作流，请检查公开权重和节点。")
                    return
                response.raise_for_status()
                prompt_id = response.json()["prompt_id"]
                if not isinstance(prompt_id, str) or not prompt_id:
                    raise ValueError
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                self.store.finish(job_id, "needs_review", error="提交结果未确认，请核对后台队列。")
                return
            self.store.submitted(job_id, prompt_id)
            return
        if time() - job["submitted"] > 5400:
            self.store.finish(job_id, "needs_review", error="查询超时，请核对后台任务状态。")
            return
        try:
            response = client.get("/history/" + job["prompt_id"])
            response.raise_for_status()
            result = response.json().get(job["prompt_id"])
        except (httpx.HTTPError, ValueError, AttributeError):
            return
        folder = self.comfy_output / "short_drama_private" / job_id
        extension = ".png" if job["kind"] == "image" else ".mp4"
        matches = sorted(folder.glob("result_*" + extension))
        files = [path for path in matches if path.is_file() and folder.resolve() in path.resolve().parents
                 and self.comfy_output in path.resolve().parents]
        if not result:
            return
        status = result.get("status", {})
        if status.get("status_str") == "error":
            self.store.finish(job_id, "failed", error="推理运行失败，请检查实例日志和显存。")
        elif status.get("completed") and files:
            self.publish(job, files[0], extension)
        elif status.get("completed"):
            self.store.finish(job_id, "failed", error="推理完成后未找到媒体输出。")

    def publish(self, job, source, extension):
        target = self.exports / (job["id"] + extension)
        part = target.with_name(target.stem + ".part" + extension)
        try:
            if extension == ".png":
                with Image.open(source) as image:
                    rgb = image.convert("RGB")
                    rgb.info.clear()
                    rgb.save(part, format="PNG")
            else:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source),
                                "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", "-1",
                                "-map_chapters", "-1", "-sn", "-dn", "-c", "copy",
                                "-movflags", "+faststart", str(part)], check=True, timeout=90,
                               capture_output=True)
            part.replace(target)
        except (OSError, ValueError, subprocess.SubprocessError):
            self.store.finish(job["id"], "failed", error="无法导出干净的媒体文件。")
            return
        finally:
            if part.exists():
                part.unlink()
        self.store.finish(job["id"], "completed", result=target.name)
