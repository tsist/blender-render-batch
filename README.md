# Blender Render Batch

[下载 Native Shot 1.1.0 · Windows x64 ZIP](https://github.com/tsist/blender-render-batch/releases/download/v1.1.0/render-batch-native-1.1.0.zip) · [安装和排错 / Installation and troubleshooting](runtime/tools/render_batch_workflow_addon/INSTALL.md) · [Agent skill](skills/blender-render-batch/SKILL.md)

## 在 Blender 里出第一张图

Windows x64 上的 Blender 5.3 可以直接用 **Native Shot** 渲染当前场景。需要支持 Vulkan 1.3 的 NVIDIA 显卡及驱动，设备还须满足[内核要求](runtime/tools/render_batch_workflow_addon/native_shot/kernel/src/BUILD.md)。没有 CPU 回退。一个 ZIP 内含面板、机器人示例、内核、源码和技能副本。直接出图无需配套工程、命令行、另装 Python 或 FFmpeg。

1. 在「编辑 → 偏好设置 → 获取扩展」右上角菜单选「从磁盘安装」，直接选上方的 `render-batch-native-1.1.0.zip` 并启用。请使用发布页的安装包，GitHub 自动生成的源码压缩包不能直接安装。
2. 在 3D 视图按 **N**，打开「渲染批次」，选「自研渲染器」。保持「使用旧版冻结清单」关闭。点「新建机器人示例」或按 **F3** 搜索该名称。切到新建的独立示例场景后按 **F12**，在 Render Result 里选「图像 → 另存为」。
3. 渲自己的场景时，点「渲染当前帧」，或在渲染属性选 **Native Shot**，按 **F12**。动画先设输出目录、格式与帧段，再按 **Ctrl+F12**。渲染属性里的 Native Shot 面板可调采样网格（1–8）和透视相机的投影阴影。

使用透视或正交相机，最多 8 盏可见灯，关闭渲染区域与多视图。输出宽高各 16–4096 像素，总像素数上限为 4096 × 2160。建议用 Standard 查看示例。使用原理化 BSDF 的纯色或直连的 8 位 sRGB 基础色贴图，详细接法见[安装说明](runtime/tools/render_batch_workflow_addon/INSTALL.md)。

## First render in Blender

[Download the extension ZIP](https://github.com/tsist/blender-render-batch/releases/download/v1.1.0/render-batch-native-1.1.0.zip) for Blender 5.3 on Windows x64. Native Shot requires an NVIDIA GPU and driver supporting Vulkan 1.3 and the [kernel's device features](runtime/tools/render_batch_workflow_addon/native_shot/kernel/src/BUILD.md). There is no CPU fallback. The ZIP includes the panel, robot demo, kernel, corresponding source and agent skill. Direct rendering needs no companion project, CLI, separate Python or FFmpeg.

1. In **Edit → Preferences → Get Extensions**, open the top-right menu and choose **Install from Disk**. Select `render-batch-native-1.1.0.zip` as downloaded and enable the extension. GitHub's automatic source archive is for developers.
2. Press **N** in the 3D Viewport. Open **渲染批次** (Render Batch), select **自研渲染器** (Native renderer) and leave **使用旧版冻结清单** off. Click **新建机器人示例** or search for that label with **F3**. This creates and selects a separate demo scene. Press **F12**, then choose **Image → Save As** in Render Result.
3. In your own scene click **渲染当前帧** (Render current frame), or select **Native Shot** in Render Properties and press **F12**. For animation, set an output directory, format and frame range, then press **Ctrl+F12**. The Native Shot panel in Render Properties controls the sample grid (1–8) and projected shadows for perspective cameras.

Use a perspective or orthographic camera and up to eight visible lights. Disable Render Region and Multi-View. Each output side must be 16–4096 pixels with at most 4096 × 2160 pixels in total. Try the Standard view transform for the demo. Use a solid Principled BSDF base color or a directly linked 8-bit sRGB image. See the [installation guide](runtime/tools/render_batch_workflow_addon/INSTALL.md) for material and UV requirements.

## 复查与构建 / Verification and builds

要使用随包技能，在 Blender 之外另解压一份 ZIP，将 `skills/blender-render-batch` 目录复制到所用 Agent 的技能目录。Blender 单独渲染不需要 Agent。
在空白的后台 Blender 进程中运行下方测试。它会生成独立场景，比较改灯、变焦、侧栏渲染和贴图变化，再输出两帧动画。输出目录须为新目录。

The optional agent skill is in `skills/blender-render-batch`. Copy that folder to your agent's skill directory if desired.
After enabling the extension, run the following from this checkout or an extracted ZIP with Blender on PATH. Use a new output directory.

```powershell
blender -b --offline-mode --disable-autoexec --python-exit-code 1 --python tests/native_smoke.py -- native-test
```

To create the extension ZIP and SHA256SUMS from a clean source checkout, run `python -B package_native.py dist` with Python 3.11 or newer and an empty output directory. See the [kernel build and verification guide](runtime/tools/render_batch_workflow_addon/native_shot/kernel/src/BUILD.md) to rebuild the Windows workers and shaders.

## 其他工作流 / Other workflows

| 用途 / Task | 所需工具 / Requirements |
| --- | --- |
| 当前场景和机器人示例 / Current scene and demo | 上方安装包即可。Use the extension ZIP above. |
| 旧版冻结 JSON / Legacy frozen shots | 在「自研渲染器」下勾选「使用旧版冻结清单」，选配套工程启动器。Enable the legacy manifest option and select a matching project launcher. The portable CLI cannot run these captures. |
| 常规多镜头批渲染 / Ordinary shot batches | 保留仓库文件并另备编码工具。Keep the repository on disk and supply the tools below. |
| Linux 和 Colab / Linux and Colab | Linux 仅支持下方明确启用的 CPU 流程。See the Linux CPU options below or the separate [Colab guide](skills/blender-render-batch/references/colab.md). |

## Windows 便携批处理 / Portable Windows batches

普通批次使用已保存的 Blender 工程和按顺序排列的镜头清单，输出 1920 × 1080、24 fps 的无损 PNG 序列和 BT.709 H.264 审片。便携版不支持多层 EXR 或合成。失败镜头可在审片中保留占位，修复后用同一批次续跑。下方脚本在仓库根目录运行，示例目录须为新目录。

The portable launcher renders ordered shots from saved Blender projects. It produces lossless PNG frames, per-frame records and BT.709 H.264 reviews at 1920 × 1080, 24 fps SDR. Use 16:9 without multilayer EXR or compositing. Failed shots can leave marked placeholders in the ordered review. Resume the same batch after resolving the cause.

Keep the repository or CLI bundle on disk. Use PowerShell 7, Blender's bundled Python or Python 3.13, and FFmpeg plus FFprobe with `zscale`, `libx264` and `drawtext`. Set `BLENDERCTL_PYTHON` to override the Python interpreter. Run this example from the repository root with a new `demo-output` directory.

```powershell
$Blender = (Get-Command blender.exe).Source
$FFmpeg = (Get-Command ffmpeg.exe).Source
$FFprobe = (Get-Command ffprobe.exe).Source
& $Blender --background --factory-startup --offline-mode --disable-autoexec --python-exit-code 49 --python examples/create_demo.py -- demo-output
if ($LASTEXITCODE -ne 0) { throw 'Demo creation failed' }
$Batch = .\blenderctl.ps1 --blender $Blender --async render batch submit --manifest demo-output/render-request.json --ffmpeg $FFmpeg --ffprobe $FFprobe | ConvertFrom-Json
if (-not $Batch.ok) { throw $Batch.error.message }
$BatchId = $Batch.data.batch_id
$Batch.artifacts.batch_directory
.\blenderctl.ps1 render batch wait $BatchId --wait-seconds 30
```

Use the same absolute `--jobs-dir` across operations if you override the default. In **渲染批次**, select the returned batch directory or locate a batch by saved project and job root. For panel resume select this repository's `blenderctl.ps1`. See the [manifest guide](skills/blender-render-batch/references/local-1.0.md) for the 1.0 schema. Check `render batch --help` for portable commands. Full-project release selectors and JSON requests require a separate launcher.

Earlier checks covered Windows Blender 5.3.0 with a CPU Cycles batch and Blender 5.2.1 with Cycles and EEVEE. GPU admission uses driver telemetry where available. The separate Linux Cycles workflow retains its Blender 5.2.1 pin. These checks concern the batch runner only.

## Linux CPU workflows

Use the repository and a trusted local working directory. Preflight checks inputs only. Rendering requires an explicit choice of `--linux-frames-only` or `--linux-cpu-review` and the isolation tools listed below. The review path is limited to 128 final frames. Linux has no Native Shot GPU worker or default Windows movie workflow.

### Linux · 先检查批次输入（不渲染）

`python3 batch_cli.py --blender /absolute/path/to/blender --jobs-dir /absolute/private/jobs render batch preflight --manifest /absolute/path/to/batch.json`

该命令只适用于本机可信项目和自有工作目录。它复制清单列出的文件到新的私有目录，核对预期 SHA-256，再以离线 Blender 重新打开副本，检查场景、视图层、相机、帧域和源设置。成功回执的 `render_started` 为 `false`。文件发布不覆盖已有目标。源文件中途更换则拒绝。Linux 快照不提供 Windows 独占写入保护。不检查未列出的外链，不接受模拟缓存回执，预检作业支持中断后整份重查，不复用旧尝试里的部分结果。Linux 默认完整影片 submit/resume 仍不支持。预检通过不代表设备、视频编码或整批渲染已通过。

为长预检加上 `--job-id shot-check`，即可在另一个终端通过同一个
`--jobs-dir` 执行 `render batch preflight-status shot-check`、
`preflight-cancel shot-check`，或在预检已中断后执行
`preflight-resume shot-check`。取消只作用于这个**输入检查**。
续查按原清单哈希重新复制并打开输入。一个作业同时只允许一个预检写入者。
只有最终的 `preflight.json` 回执表示成功。第一次调用及续查都在前台运行。
只用本机可信且私有的目录、支持 flock、硬链接和 `renameat2(RENAME_NOREPLACE)` 的本地文件系统。
在登记目录前中断时可用同名重新提交。若登记完成后中断，可按同名续查。登记前中断可能保留
不参与任务记录的隐藏暂存目录 `.preflight-init-*`。该流程不提供
敌对同账户写入隔离、断电持久化保证或生产渲染子进程树的资源限制。

### Linux · 受保护的本地 CPU 帧序列（显式启用，实验性）

`python3 batch_cli.py --blender /opt/blender/blender --jobs-dir /private/jobs render batch submit --linux-frames-only --linux-job-id 0123456789abcdef --manifest /absolute/shot.json`

此命令会启动 Blender 渲帧，不是预检。仅限可信、本机、已获准渲染的 CPU Cycles 工程。
前台或受控 shell 运行，用同一 jobs-dir 执行 `render batch status|wait|cancel|resume ID`。
需 bubblewrap（可用的用户、挂载和 PID 命名空间）、Pillow、memfd 封印、flock，以及支持
RENAME_NOREPLACE 的本地文件系统。不降级成直接启动。不接受 GPU、模拟缓存、未列出的外链。
预览 480×270、正式帧 1920×1080，8-bit RGB(A) PNG。每帧位于
`linux-frames/ID/frames/SHOT/STAGE/FRAME/`，PNG 和绑定工程、配置及帧号的收据共同发布。
续跑从私有冻结输入重开。原工程和原清单此时可离线。已有帧逐一校验并完整解码，冲突保留现场。

此模式**不交付** H.264、占位片或 GPU 性能保证。默认影片工作流程仍在 Windows。Linux 审片需要下方独立开关。
Blender 只看到系统运行库、指定的便携版安装、冻结输入、单次尝试目录。没有原工程目录和个人 HOME。
每个进程使用私有 PID 命名空间。使用 Blender 离线模式（不声称禁用了内核网络）。
仅在自己管理的私有目录内使用。命令及基础设施用真实 Blender 5.3 源场景读取和明确标记
的合成 PNG 测试过。原生 Cycles 画面质量未验。

**本地审片短片**另用 `--linux-cpu-review --ffmpeg /usr/bin/ffmpeg --ffprobe /usr/bin/ffprobe`
代替 `--linux-frames-only`。这条路径先检查 zscale/libx264，再编码各镜预览、各镜正式帧以及按镜头表顺序拼接的正式审片。
FFprobe 逐帧核对 24 fps 时间戳、画幅和 BT.709 标记，并以 FFmpeg 完整解码验证。已验影片与已排序帧哈希共同发布。
原生帧仍独立保留。一个本地可信短批最多 128 个正式帧，每次编码最多 256 MiB 已压缩 PNG。
单镜失败会保留已完成帧，不自动造占位片。GPU、后台和大型批次没有在此路径启用。
本版用**合成 PNG**完成真实 FFmpeg/FFprobe 编解码与调度测试。没有把合成画面当成 Blender 实渲。

使用 **Linux 插件面板**时，在“渲染批次”中选择这份发行包的 `batch_cli.py` 和已装 Pillow 的本机 Python 解释器，然后显式勾选“启用本地 CPU 短批审片（会渲帧）”。不从打开的工程或 PATH 猜测 CLI 脚本。
默认未启用。只接收 CPU Cycles、16:9、24 fps、一个机位、最多 128 个正式帧，不接受多层 EXR 或合成。提交、暂停、选择批次目录后续跑均经同一公共 CLI，面板提交先另存私有副本。此接口用 Blender 后台实际注册/调用运算符与合成帧替身验证。未测屏幕布局或真实算图。

## License

GPL-3.0-or-later. The local runner incorporates code from [blenderctl](https://github.com/tsist/blenderctl). See [LICENSE](LICENSE) and [NOTICE](NOTICE.md).
