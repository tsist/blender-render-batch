---
name: blender-render-batch
description: 在 Blender 5.3 中用 Native Shot 直接渲染当前帧、动画或机器人示例，检查相机、材质和 UV。也用于按镜头表提交常规批渲染、核验 PNG 与 H.264 审片、暂停与续跑，以及处理已有的旧版冻结清单。Use for Native Shot rendering in Blender, ordered shot batches, output checks and recovery.
metadata:
  version: "1.1.0"
---

# Blender 渲染与多镜头批处理 / Blender Render Batch

先判断交付物。当前场景的一张图或一段动画可直接用 Native Shot。需要逐镜进度、校验记录、暂停续跑和整组审片时，用独立批处理流程。只有现成的旧版冻结 JSON 才使用旧版入口。保留用户原场景和已有输出，先用工作副本或独立示例做代表帧检查。

## Native Shot 直接渲染

1. 使用 Windows x64、Blender 5.3 和支持 Vulkan 1.3 的 NVIDIA 显卡及驱动。设备还需满足[内核要求](https://github.com/tsist/blender-render-batch/blob/v1.1.0/runtime/tools/render_batch_workflow_addon/native_shot/kernel/src/BUILD.md)，没有 CPU 回退。按[安装指南](https://github.com/tsist/blender-render-batch/blob/v1.1.0/runtime/tools/render_batch_workflow_addon/INSTALL.md)从磁盘安装[发行包](https://github.com/tsist/blender-render-batch/releases/download/v1.1.0/render-batch-native-1.1.0.zip)，无需另备配套工程、命令行、独立 Python 或 FFmpeg。
2. 在 3D 视图按 **N**，打开「渲染批次」并选「自研渲染器」。保持「使用旧版冻结清单」关闭。要测试环境，点「新建机器人示例」或按 **F3** 搜索该名称。它会在当前文件中新建并切换到独立场景。按 **F12**，检查 Render Result 的 Combined 画面。示例使用 Standard 视图变换。
3. 用自己的场景时，切回目标场景，选好活动相机，点「渲染当前帧」。该按钮会切换场景引擎并开始渲染。也可以在渲染属性中选择 **Native Shot**（`NATIVE_SHOT`）后按 **F12**。单帧用「图像 → 另存为」，再打开保存的图检查尺寸、构图和贴图。
4. 在渲染属性的 Native Shot 面板调整「采样网格」（每轴 1–8，默认 2）和「投影阴影」（限透视相机）。动画先设新输出目录、帧段和格式。试算有运动的连续短段并回放，确认轮廓、阴影和贴图稳定，再按 **Ctrl+F12** 渲染所需帧段。检查帧数、首尾帧和连播结果。

### 当前场景检查

- 当前背景由内核绘制，固定不透明。透明贴图的投影按完整三角形计算。采样网格设为 4 时使用 32 个子样本。
- 启用透视或正交相机，聚光灯需要透视相机。最多 8 盏可见灯。点光按场景包围盒中心指向灯位的方向近似。关闭渲染区域和多视图。按百分比换算后的宽高各为 16–4096 像素，总像素数不超过 4096 × 2160。
- 确认活动视图层有可渲染的网格、文字、曲线或曲面。求值后最多 2400 万个三角形角点。其他几何类型先在副本里转成网格。
- 原理化 BSDF 直接接到活动材质输出。金属度和粗糙度用常量。基础色各通道为 0–1 或直连图像纹理的颜色输出。Alpha 为 1 或来自同一图像的 Alpha 输出。复杂节点可能被拒绝或忽略。
- 使用 8 位 sRGB 文件图或生成图，平直投影、重复延展、线性插值，矢量输入留空。设置活动渲染 UV。最多 64 个纹理槽，每边上限 8192 像素，解码后的 RGBA 图集含索引最多 120 MiB。

## Windows 常规多镜头批处理

保留[仓库](https://github.com/tsist/blender-render-batch/tree/v1.1.0)和便携启动器。使用 PowerShell 7、Blender 自带的 Python 或 Python 3.13，以及带 `zscale`、`libx264` 和 `drawtext` 的 FFmpeg 与同版 FFprobe。便携流程处理已保存的常规 .blend 工程，输出 1920 × 1080、24 fps、SDR 的 PNG 序列和 BT.709 H.264 审片。使用 16:9 画幅，关闭多层 EXR、合成、VSE、渲染区域和多视图。

1. 从仓库根目录运行 `.\blenderctl.ps1 render batch --help`。用 `render devices` 查询设备。核对镜头顺序、场景、视图层、机位、首末帧、分辨率和帧率。先试一张代表帧，运镜、描边和模拟用连续短段。确认实际设备、降噪、显存与缓存覆盖范围。
2. 按[清单字段](https://github.com/tsist/blender-render-batch/blob/v1.1.0/skills/blender-render-batch/references/local-1.0.md)写本地 1.0 UTF-8 JSON。按顺序列出 1–32 个镜头，`settings` 使用 `source`。核对工程及外部资源的 SHA-256，有受管缓存时核对相应记录。Cycles 的 CUDA 或 OptiX 使用实查的设备 ID，CPU 需显式选择。EEVEE 和 Workbench 使用 GRAPHICS。便携命令以本地帮助为准，参考里的发行版选择和 JSON 请求属于其他启动器。
3. 将下方变量设为实际绝对路径。提交后保存返回的批次目录和编号。各次操作沿用相同的 `--jobs-dir`。

```powershell
$ctl = './blenderctl.ps1'
$batch = & $ctl --blender $blender --jobs-dir $jobs --async render batch submit --manifest $manifest --ffmpeg $ffmpeg --ffprobe $ffprobe | ConvertFrom-Json
if (-not $batch.ok) { throw $batch.error.message }
$batchId = $batch.data.batch_id
$batch.artifacts.batch_directory
& $ctl --jobs-dir $jobs render batch wait $batchId --wait-seconds 30
& $ctl --jobs-dir $jobs render batch status $batchId
```

4. `wait` 单次最多等待 55 秒。核对真实状态和逐镜结果。需要暂停时执行 `& $ctl --jobs-dir $jobs render batch cancel $batchId`，等待 `paused`。查看各镜的 `preview-frames.json`、`final-frames.json` 和失败日志。输入未变时用 `& $ctl --jobs-dir $jobs --async render batch resume $batchId` 复核并续跑。修改源工程、缓存、设备或降噪设置后另起新批次。
5. 对照帧清单检查路径、帧号、哈希与解码。按原尺寸查看 PNG，再播放逐镜和整组影片，检查帧率、切点、色彩和闪烁。失败镜头可能保留占位段，明确标出未交付镜头。交接时附上原图目录、实际完成帧段、审片和未解决问题。

## 旧版冻结清单、Linux 和 Colab

- **旧版冻结清单**仅用于已冻结的 Encore、Dye 或 Native Shot 镜头。在 Windows 侧栏「批次管理」选择支持这些镜头的配套工程启动器，进「自研渲染器」勾选「使用旧版冻结清单」，选择可信 JSON。核对索引、哈希、资源和程序版本。常规工程另建批次。Dye 单帧查终稿 PNG，Native Shot 单帧也可能输出 MP4。更改输入后重新冻结。发行包不含该工程启动器，便携命令行也不能执行这类清单。
- **Linux** 先查[运行条件和完整命令](https://github.com/tsist/blender-render-batch/tree/v1.1.0)。`preflight` 仅查输入。受保护的本地 CPU Cycles 流程需显式启用 `--linux-frames-only` 或 `--linux-cpu-review`，使用可信私有目录、bubblewrap 和 Pillow。审片模式最多 128 个正式帧，每次编码的压缩 PNG 总量最多 256 MiB。无 GPU、后台或自动占位，无法运行 Windows 的 Native Shot 内核。
- **Colab** 仅在用户要求远端渲染时使用。按[远端指南](https://github.com/tsist/blender-render-batch/blob/v1.1.0/skills/blender-render-batch/references/colab.md)核对资源和授权，先用代表镜头验证实际分配的设备和输出。

## English quick reference

For direct rendering, install the [Windows x64 ZIP](https://github.com/tsist/blender-render-batch/releases/download/v1.1.0/render-batch-native-1.1.0.zip) in Blender 5.3 with **Install from Disk**. Native Shot requires an NVIDIA Vulkan 1.3 device. No separate project, CLI, Python installation or FFmpeg is needed. In the 3D Viewport press **N**, open **渲染批次**, select **自研渲染器** and leave **使用旧版冻结清单** off. Click **渲染当前帧** for the current frame. For a separate demo scene, search **新建机器人示例** with **F3**, then press **F12** and use **Image → Save As**.

For your scene select **Native Shot** (`NATIVE_SHOT`) in Render Properties. Check a still with **F12**, then choose a fresh output directory, format and frame range before **Ctrl+F12**. Check saved frames and play a short sequence before a full run. See the [bilingual guide](https://github.com/tsist/blender-render-batch/blob/v1.1.0/runtime/tools/render_batch_workflow_addon/INSTALL.md) for supported materials, lights and resolution.

Use the separate portable launcher for ordered ordinary shots and H.264 reviews. Keep the jobs directory and batch ID for recovery. Verify frame records and decoded media, and report any placeholder shots. Legacy frozen JSON requires a compatible project launcher. Linux CPU jobs require explicit opt-in. See the [batch instructions](https://github.com/tsist/blender-render-batch/tree/v1.1.0) for dependencies and limits.
