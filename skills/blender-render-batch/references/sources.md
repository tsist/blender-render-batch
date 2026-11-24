# 版本证据、契约与历史验收索引

本文件集中存放批渲染相关的契约文档、运行发行版说明、Colab 官方接口资料与历史验收回执路径，正文技能保持聚焦当下操作。需要实时查当前宿主与动作清单时，直接运行 `blenderctl.ps1 discover --product render-batch`。

## 项目契约与工作流文档

- **镜头交接、面板找回与批渲染工作流**：`<PROJECT_ROOT>/docs/cli/workflows/shot-timing.md`
- **阶段 12 渲染媒体工作流**：`<PROJECT_ROOT>/docs/cli/阶段12渲染媒体工作流.md`
- **批渲染动作范围说明**：`work/audit/<batch>/`
- **便携批渲染与 Colab 仓库**：
  - 便携 CLI：`<PROJECT_ROOT>/opensource/blender-render-batch/batch_cli.py`
  - Colab 便携 Notebook：`<PROJECT_ROOT>/opensource/blender-render-batch/colab/Blender-Cycles-Colab.ipynb`
  - Colab 便携说明：`<PROJECT_ROOT>/opensource/blender-render-batch/skills/blender-render-batch/references/colab.md`

## 本地发行版与历史实跑证据

- **默认批运行时 `0.2.2`（公共入口默认）**：
  - 双宿主与 JSON 协议控制实测：`work/audit/<batch>/`
  - 暂停、恢复与帧复用验证：`work/audit/<batch>/`
- **公开面板与便携批渲染 `0.3.0`（`--render-batch-release 0.3.0`）**：
  - 历史批次识别与新提交验收：`work/audit/<batch>/`
  - 双镜批次与原生面板恢复：`work/audit/<batch>/`
  - 固定版双镜头提交、暂停、等待与恢复验收：`work/audit/<batch>/`
- **本地候选 `0.3.1-dev`（`--render-batch-release 0.3.1-dev`，支持 `SOURCE_V1` 按镜头帧段校验相机标记）**：
  - 候选补丁与签名说明：`work/audit/<batch>/`
  - Windows Blender 5.3.0 三镜实跑与恢复：`work/audit/<batch>/`
  - 0.3.0 面板跨版本读取 0.3.1-dev 双镜批次：`work/audit/<batch>/`
  - 双镜终稿交接 VSE 原位换片：`work/audit/<batch>/`
- **已批准的本地调度预设**：
  - [粒子喷泉 OptiX 8 线程预设](../presets/particle-fountain-optix-8-threads-v1.json)（含连续对比视频、原尺寸细节图与墙钟计时证据路径）。

## Colab 远端参考与实测回执

- **本地端到端实测回执（Tesla T4 双镜分段回读与换机恢复）**：`work/audit/<batch>/`
- **Tao 账号私有参考目录与试跑副本**：
  - 私有环境目录：https://drive.google.com/drive/folders/1AXkK6W9-QEhHdLoW8ldxWutfWn-O1mlp
  - 新版私有试跑文件夹：https://drive.google.com/drive/folders/1itDhV43gVFI_lDuVx-_gsdRubRldsLJx
  - 双镜头试跑副本：https://colab.research.google.com/drive/1q5PH2w1pAaXJYTO1PfWV3bMlQlIAGnPg
  - 早期参考 Notebook（v0.1.0）：https://colab.research.google.com/drive/1PKKATOweeJBXSEdpE5zWF3MPjGpRSL_z
- **Google 官方接口与额度文档**：
  - [托管 Colab MCP](https://developers.google.com/colab/api/reference/mcp)
  - [execute_code 执行与重接](https://developers.google.com/colab/api/reference/mcp/tools_list/execute_code)
  - [get_runtime 与运行时文件接口](https://developers.google.com/colab/api/reference/mcp/tools_list/get_runtime)
  - [delete_runtime 释放运行时](https://developers.google.com/colab/api/reference/mcp/tools_list/delete_runtime)
  - [Google Drive 上传指南](https://developers.google.com/workspace/drive/api/guides/manage-uploads)
  - [Colab FAQ](https://research.google.com/colaboratory/intl/en-GB/faq.html)
  - [Google AI Pro 权益说明](https://support.google.com/googleone/answer/14534406)
  - [Colab 计划与额度页](https://colab.research.google.com/signup)
