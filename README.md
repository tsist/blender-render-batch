# Blender Render Batch

Render an ordered list of Blender animation shots in the background. Get preview and final review movies, lossless frame sequences, and per-frame verification records. The Blender sidebar can inspect the batch and request resume. Failed shots can leave marked placeholders in the ordered review while completed shots remain available.

## Install and run on Windows

1. Install the **Render Batch Workflow** ZIP from [GitHub Releases](https://github.com/tsist/blender-render-batch/releases) using Blender's **Preferences → Get Extensions → Install from Disk**. Use Blender 5.3.0 or 5.2.1 LTS on Windows.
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

See the [agent skill](skills/blender-render-batch/SKILL.md), [local manifest and commands](skills/blender-render-batch/references/local.md), and [Colab guide](skills/blender-render-batch/references/colab.md).

## Scope

The 1920×1080, 24 fps SDR profile produces lossless PNG frames and a BT.709 H.264 review. On Windows, the Blender 5.3.0 migration was tested with a CPU Cycles batch. The Blender 5.2.1 baseline covers Cycles and EEVEE. The separate Linux Cycles workflow keeps its verified Blender 5.2.1 pin. GPU admission uses driver telemetry when available.

## License

GPL-3.0-or-later. The local runner incorporates code from [blenderctl](https://github.com/tsist/blenderctl). See [LICENSE](LICENSE) and [NOTICE](NOTICE.md).

### Linux：先检查批次输入（不渲染）

`python3 batch_cli.py --blender /absolute/path/to/blender --jobs-dir /absolute/private/jobs render batch preflight --manifest /absolute/path/to/batch.json`

该命令只适用于本机可信项目和自有工作目录。它复制清单列出的文件到新的私有目录，核对预期 SHA-256，再以离线 Blender 重新打开副本，检查场景、视图层、相机、帧域和源设置。成功回执的 `render_started` 为 `false`。文件发布不覆盖已有目标；源文件中途更换则拒绝。Linux 快照不提供 Windows 独占写入保护；不检查未列出的外链，不接受模拟缓存回执，预检作业支持中断后整份重查，不复用旧尝试里的部分结果。Linux 本地生产 submit/resume 仍不支持；预检通过不代表设备、视频编码或整批渲染已通过。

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
