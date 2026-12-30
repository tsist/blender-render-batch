# Blender Render Batch

Render an ordered list of Blender animation shots in the background. Get preview and final review movies, lossless frame sequences, and per-frame verification records. The Blender sidebar can inspect the batch and request resume. Failed shots can leave marked placeholders in the ordered review while completed shots remain available.

## Blender 5.3 on Windows

[Download the tested Windows extension](packages/render-batch-1.0.0-native-cg.zip) for an installation with a compatible full project launcher. The ZIP contains the panel and its background worker. The native renderer, its GPU binaries and captured scenes are separate dependencies. The portable CLI in this repository accepts ordinary Blender projects and cannot execute native captures.

In the **渲染批次** sidebar, select the full project’s `blenderctl.ps1`, choose **自研渲染器**, and select a trusted, frozen JSON batch. This keeps the current scene open. Use the shot’s **final** output to inspect a Dye still. A Native Shot can produce a movie even for a single frame. See the [agent skill](skills/blender-render-batch/SKILL.md) for input and recovery requirements.

Both the earlier build and this ZIP report 1.0.0. Check that **自研渲染器** appears in the engine list after enabling the extension. The [source tree](runtime/tools/render_batch_workflow_addon) also retains the Linux CPU workflow and guards for the portable launcher. The Windows ZIP is the tested project build.

## Portable batch example on Windows

1. For the portable launcher on Windows with Blender 5.3, build the sidebar ZIP from this checkout. Run the command below at the repository root, then choose **Preferences → Get Extensions → Install from Disk**. The portable profile uses 16:9 at 24 fps without multilayer EXR or compositing. The Windows native ZIP above requires the full project launcher.

   ```powershell
   git archive --format=zip --output=render-batch-panel.zip HEAD:runtime/tools/render_batch_workflow_addon
   ```

2. Keep the release source or CLI bundle on disk. Use PowerShell 7, the selected Blender installation's bundled Python or Python 3.13, and FFmpeg plus FFprobe with `zscale`, `libx264`, and `drawtext`. Install Blender and FFmpeg separately.
3. Generate an entirely procedural demo. The argument after `--` is a new directory.

```powershell
$Blender = (Get-Command blender.exe).Source
$FFmpeg = (Get-Command ffmpeg.exe).Source
$FFprobe = (Get-Command ffprobe.exe).Source
& $Blender --background --factory-startup --offline-mode --disable-autoexec --python-exit-code 49 --python examples/create_demo.py -- demo-output
.\blenderctl.ps1 --blender $Blender --async render batch submit --manifest demo-output/render-request.json --ffmpeg $FFmpeg --ffprobe $FFprobe
.\blenderctl.ps1 render batch wait $BatchId --wait-seconds 30
```

You may set `BLENDERCTL_PYTHON` to the path of your Python interpreter. Use `--jobs-dir` with the same absolute path for every operation on the same batch.

Open the **渲染批次 (Render Batch)** tab in Blender's 3D View sidebar. Set the batch directory from the CLI receipt, or locate a batch for the saved project from the job root. To resume from the panel, select the release's `blenderctl.ps1` launcher.

See the [agent skill](skills/blender-render-batch/SKILL.md), [local manifest and commands](skills/blender-render-batch/references/local-1.0.md), and [Colab guide](skills/blender-render-batch/references/colab.md).

## Scope

The 1920×1080, 24 fps SDR profile produces lossless PNG frames and a BT.709 H.264 review. On Windows, the Blender 5.3.0 migration was tested with a CPU Cycles batch. The Blender 5.2.1 baseline covers Cycles and EEVEE. The separate Linux Cycles workflow keeps its verified Blender 5.2.1 pin. GPU admission uses driver telemetry when available.

## License

GPL-3.0-or-later. The local runner incorporates code from [blenderctl](https://github.com/tsist/blenderctl). See [LICENSE](LICENSE) and [NOTICE](NOTICE.md).

### Linux：先检查批次输入（不渲染）

`python3 batch_cli.py --blender /absolute/path/to/blender --jobs-dir /absolute/private/jobs render batch preflight --manifest /absolute/path/to/batch.json`

该命令只适用于本机可信项目和自有工作目录。它复制清单列出的文件到新的私有目录，核对预期 SHA-256，再以离线 Blender 重新打开副本，检查场景、视图层、相机、帧域和源设置。成功回执的 `render_started` 为 `false`。文件发布不覆盖已有目标；源文件中途更换则拒绝。Linux 快照不提供 Windows 独占写入保护；不检查未列出的外链，不接受模拟缓存回执，预检作业支持中断后整份重查，不复用旧尝试里的部分结果。Linux 默认完整影片 submit/resume 仍不支持；预检通过不代表设备、视频编码或整批渲染已通过。

为长预检加上 `--job-id shot-check`，即可在另一个终端通过同一个
`--jobs-dir` 执行 `render batch preflight-status shot-check`、
`preflight-cancel shot-check`，或在预检已中断后执行
`preflight-resume shot-check`。取消只作用于这个**输入检查**。
续查按原清单哈希重新复制并打开输入。一个作业同时只允许一个预检写入者；
只有最终的 `preflight.json` 回执表示成功。第一次调用及续查都在前台运行。
只用本机可信且私有的目录、支持 flock、硬链接和 `renameat2(RENAME_NOREPLACE)` 的本地文件系统。
在登记目录前中断时可用同名重新提交。若登记完成后中断，可按同名续查。登记前中断可能保留
不参与任务记录的隐藏暂存目录 `.preflight-init-*`。该流程不提供
敌对同账户写入隔离、断电持久化保证或生产渲染子进程树的资源限制。

### Linux：受保护的本地 CPU 帧序列（显式启用，实验性）

`python3 batch_cli.py --blender /opt/blender/blender --jobs-dir /private/jobs render batch submit --linux-frames-only --linux-job-id 0123456789abcdef --manifest /absolute/shot.json`

此命令会启动 Blender 渲帧，不是预检。仅限可信、本机、已获准渲染的 CPU Cycles 工程；
前台或受控 shell 运行，用同一 jobs-dir 执行 `render batch status|wait|cancel|resume ID`。
需 bubblewrap（可用的用户、挂载和 PID 命名空间）、Pillow、memfd 封印、flock，以及支持
RENAME_NOREPLACE 的本地文件系统；不降级成直接启动。不接受 GPU、模拟缓存、未列出的外链。
预览 480×270、正式帧 1920×1080，8-bit RGB(A) PNG。每帧位于
`linux-frames/ID/frames/SHOT/STAGE/FRAME/`，PNG 和绑定工程、配置及帧号的收据共同发布。
续跑从私有冻结输入重开；原工程和原清单此时可离线。已有帧逐一校验并完整解码，冲突保留现场。

此模式**不交付** H.264、占位片或 GPU 性能保证；默认影片工作流程仍在 Windows；Linux 审片需要下方独立开关。
Blender 只看到系统运行库、指定的便携版安装、冻结输入、单次尝试目录；没有原工程目录和个人 HOME。
每个进程使用私有 PID 命名空间；使用 Blender 离线模式（不声称禁用了内核网络）。
仅在自己管理的私有目录内使用。命令及基础设施用真实 Blender 5.3 源场景读取和明确标记
的合成 PNG 测试过；原生 Cycles 画面质量未验。

**本地审片短片**另用 `--linux-cpu-review --ffmpeg /usr/bin/ffmpeg --ffprobe /usr/bin/ffprobe`
代替 `--linux-frames-only`。这条路径先检查 zscale/libx264，再编码各镜预览、各镜正式帧以及按镜头表顺序拼接的正式审片。
FFprobe 逐帧核对 24 fps 时间戳、画幅和 BT.709 标记，并以 FFmpeg 完整解码验证。已验影片与已排序帧哈希共同发布；
原生帧仍独立保留。限制：一个本地可信短批最多 128 个正式帧，每次编码最多 256 MiB 已压缩 PNG；
单镜失败会保留已完成帧，不自动造占位片。GPU、后台和大型批次没有在此路径启用。
本版用**合成 PNG**完成真实 FFmpeg/FFprobe 编解码与调度测试；没有把合成画面当成 Blender 实渲。

**Linux 插件面板**：在“渲染批次”中选择这份发行包的 `batch_cli.py` 和已装 Pillow 的本机 Python 解释器，然后显式勾选“启用本地 CPU 短批审片（会渲帧）”。不从打开的工程或 PATH 猜测 CLI 脚本。
默认未启用。只接收 CPU Cycles、16:9、24 fps、一个机位、最多 128 个正式帧，不接受多层 EXR 或合成。提交、暂停、选择批次目录后续跑均经同一公共 CLI，面板提交先另存私有副本。此接口用 Blender 后台实际注册/调用运算符与合成帧替身验证；未测屏幕布局或真实算图。
