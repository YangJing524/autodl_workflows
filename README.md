# AutoDL Art 短剧工作流

[审核镜像制作和表单填法](AUTODL_ART.md)


同一台 AutoDL GPU 实例运行一套私有 ComfyUI 和一个 API 网关。客户只连接网关，两个生成入口分别是生图和生视频。两类任务走同一个持久队列，同一时刻向 GPU 提交一个任务。接口先返回任务 ID，再查询和下载结果。

| 接口 | 用途 |
| --- | --- |
| `POST /v1/images` | Krea 2 Turbo 生图。支持人物、场景、道具，必填锁定的 `style_id` |
| `POST /v1/videos` | MiniMax H3。支持纯文本、首帧或尾帧，以及最多 9 张参考图和 3 段参考音频 |
| `POST /v1/styles` | 锁定风格卡。可以提交定稿、用大模型读取故事简介，或直接使用内置风格 |
| `POST /v1/uploads` | 上传视频参考素材，返回 `asset_id` |
| `GET /v1/tasks/{task_id}` | 查看任务状态 |
| `GET /v1/tasks/{task_id}/result` | 下载 PNG 或带原声音轨的 MP4 |

## 在 AutoDL 实例启动

1. 使用支持 Krea 2 与 MiniMax H3 原生节点的 AutoDL ComfyUI 镜像。默认 H3 使用官方模板对应的 INT8 ConvRot 权重，优先使用匹配的 CUDA 13 推理环境。系统需有 Python 3.10+ 和 FFmpeg。确认实例使用带卡模式。
2. 将本目录上传到实例，复制 `.env.example` 为 `.env`。设置随机的 `DRAMA_API_TOKEN`，配置 ComfyUI 所在目录。API 默认监听 6008。通过 AutoDL 的 HTTPS 服务地址访问该端口。ComfyUI 推理端监听实例本机的 8188。
3. 如果镜像已经将模型链接到 AutoDL 公共仓，启动脚本会找到相同文件并建立自己的模型别名。否则从 AutoDL 公共模型库复制实际路径，填入 `PUBLIC_MODEL_MAP` 指向的 JSON。
4. 运行 `bash start_autodl.sh`。脚本检查公共挂载、逐项验证权重和所需原生节点，再启动网关。支持 Docker 的 Linux 宿主机可改用 `bash start_autodl.sh docker`，Docker 镜像运行 API 网关，GPU 推理由同机 ComfyUI 提供。

脚本只接受解析后确实位于 `/.autodl` 或 `/root/autodl-pub` 的公共权重，缺项会明确退出。权重通过软链接直接使用。网关镜像打包 API 代码和依赖，部署时绑定数据、输入、输出以及服务器密钥目录。首次启动会安装网关依赖，并创建持久队列和加密文件。

### 公共权重映射

`shared-weights.example.json` 为空表示自动识别已挂载的模型。需要显式映射时只填自动检测缺少的项，值填写 AutoDL 控制台提供的实际路径。以下文件名用于检索。

| 映射键 | 模型文件 |
| --- | --- |
| `image_model` | `krea2_turbo_fp8_scaled.safetensors` |
| `image_text` | `qwen3vl_4b_fp8_scaled.safetensors` |
| `image_vae` | `qwen_image_vae.safetensors` |
| `h3_ref_model` | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` |
| `h3_frame_model` | `minimax_h3_fl2va_pruned_int8_convrot.safetensors` |
| `h3_text` | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` |
| `h3_video_vae` | `minimax_h3_video_vae_int8_convrot.safetensors` |
| `h3_audio_vae` | `minimax_h3_audio_vae_fp32.safetensors` |

## 使用 API

所有业务接口使用 `Authorization: Bearer <密钥>`。给同一个项目的每次生图传同一个 `style_id`，保持色调、打光、镜头、材质和纹理描述一致。种子用于复现单次生成，可以让同项目各图用不同种子。要让大模型读故事定调，在服务器设置 `DRAMA_STYLE_URL`、`DRAMA_STYLE_MODEL` 和 `DRAMA_STYLE_KEY`，调用时传 `{"brief":"故事简介"}`。接口把简介交给该模型，返回五项风格卡。定调阶段只需调用一次。

```bash
BASE=https://你的AutoDL服务地址
# TOKEN 由调用环境注入

# 锁定内置短剧风格。也可以传 brief 或自有 style 对象。
curl -fsS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{}' "$BASE/v1/styles"

# 生图示例。把响应里的风格 ID 填进 STYLE。
curl -fsS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: my-drama-character-a-v1' \
  -d "{\"style_id\":\"$STYLE\",\"asset_type\":\"character\",\"prompt\":\"中年女性，灰色棉布外套，正面定妆\"}" \
  "$BASE/v1/images"

# 生视频前上传参考图。音频同样上传 1–15 秒的 PCM WAV。
curl -fsS -H "Authorization: Bearer $TOKEN" -F file=@portrait.png "$BASE/v1/uploads"

# 参考生视频。第一张上传图片对应 <Picture 1>。
curl -fsS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: my-drama-shot-a-v1' \
  -d "{\"duration\":8,\"resolution\":\"576p\",\"reference_images\":[\"$ASSET\"],\"prompt\":\"<Picture 1> 抬眼看向门口，窗外传来脚步声。只留环境声。\"}" \
  "$BASE/v1/videos"

# 查询与下载
curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE/v1/tasks/$TASK"
curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE/v1/tasks/$TASK/result" -o result.mp4
```

图片尺寸可选 `portrait`、`landscape` 或 `square`。视频时长支持 5–15 秒，帧率 24。按 H3 的有效帧数取整，提交响应含 `native_frames` 和 `fps`。参考模式给 `reference_images` 和可选的 `reference_audio`，按数组顺序引用 `<Picture 1>` 和 `<Audio 1>`。有首尾帧时用 `first_frame`、`last_frame` 选择关键帧模式。没有素材时走文生视频。竖屏是默认值，也可传 `aspect: landscape`。5–15 秒、576p 作为起步参数。

任务状态为 `queued`、`submitting`、`running`、`completed`、`failed` 或 `needs_review`。`needs_review` 表示网关无法确认原请求是否到达或完成。它会保留记录以便核对，不自动重提。重试 HTTP 请求使用同一个 `Idempotency-Key` 可以取得原任务 ID。

## 加密和实现

发布仓库使用公开演示规则。运营方可在实例运行时提供独立的加密规则包。部署时用 AES-256-GCM 密封规则，密钥和密文存入服务器私有目录。网关在服务器进程中解密，工作流参数和模型图不会通过 API 暴露。公开网关镜像排除规则源文件和密钥。生成的 PNG 和 MP4 在输出前清除工作流元数据。API 密钥以部署为单位发放，持有同一密钥的调用者共享该实例的任务和结果访问范围。

生图保留 Krea 2 Turbo 的八步推理，短剧规则侧重真实肤质、材质、实景光线和收住高光。视频沿用官方 H3 节点的 FL2VA 和 Ref2VA 思路，输出原生声音，提示词约束字幕、对白和道具连续性。接口组织参考了当前桌面端 U24 的有序参考素材和异步任务，以及 U30 的时长、画幅参数。

- [AutoDL 公共模型挂载文档](https://autodl.art/docs/app_model/)
- [AutoDL ComfyUI API 文档](https://autodl.art/docs/comfyui_api/)
- [MiniMax 官方 H3 本地部署](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/README.zh-CN.md)
- [ComfyUI 官方 H3 工作流](https://docs.comfy.org/tutorials/video/minimax/minimax-h3)
- [ComfyUI 官方 Krea 2 工作流](https://docs.comfy.org/tutorials/image/krea/krea-2)

公开挂载与商业使用许可分别处理。对外商用前请核对 [MiniMax H3 社区许可](https://huggingface.co/Comfy-Org/MiniMax-H3) 和 [Krea 2 社区许可](https://huggingface.co/Comfy-Org/Krea-2)。本包提供本地 H3-Base 路径，分辨率最高为 768 档。官方完整 2K 方案还会调用独立的官方模块。
