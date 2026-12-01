# AutoDL Art 发布镜像

建议使用单独的 GitHub 仓库 `autodl_workflows`，仓库根目录直接放 `prepare_image.sh`、`review_smoke.py` 和工作流 API 代码。

## 制作审核镜像

1. 在 AutoDL 新建一台用于制作镜像的实例。基础镜像需预装兼容 Krea 2 和 MiniMax H3 原生节点的 ComfyUI。ComfyUI 和审核环境需放在系统盘。
2. 将发布仓库克隆到 `/root/autodl_workflows`。

   ```bash
   git clone https://github.com/OWNER/autodl_workflows.git /root/autodl_workflows
   cd /root/autodl_workflows
   COMFYUI_DIR=/root/ComfyUI bash prepare_image.sh
   /root/.short-drama-api-env/bin/python review_smoke.py
   ```

   按实例实际情况设置 `COMFYUI_DIR` 和 `COMFYUI_PYTHON`。审核命令验证两条工作流能组装、规则能解密、API 路由存在。GPU 出图与视频需开机挂载公共权重后另行试跑。
3. 生成任务和测试密钥使用数据盘上的隔离目录。实际部署者可通过范例文件配置自己的 API 密钥与服务器解密材料。审核镜像只用发布仓库内的公开演示规则。
4. 关机后在实例的「更多」里选择「保存镜像」。回到 AutoDL Art 的「发布镜像」依次填 GitHub 仓库、导入保存的镜像、填写镜像 README。

## 表单建议

| 字段 | 建议 |
| --- | --- |
| GitHub 仓库地址 | `OWNER/autodl_workflows`，替换为实际仓库的拥有者和名称 |
| 镜像名称 | `short-drama-workflows` |
| 镜像描述 | Krea 2 短剧人物、场景与道具生图，MiniMax H3 生视频。支持风格卡、有序参考素材、异步任务和 AutoDL 公共权重。 |

首次运行与 API 请求见 [运行说明](README.md#在-autodl-实例启动)。权重来自 AutoDL 公共挂载。 [AutoDL Art 镜像说明](https://www.autodl.art/docs/image/) · [AutoDL 保存镜像](https://api.autodl.com/docs/image/)
