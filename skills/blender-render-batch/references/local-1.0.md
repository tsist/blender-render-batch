# 本地批渲染清单、命令与状态细则

本指南说明如何在 Windows 本机用 `blenderctl.ps1` 组装镜头清单、控制批次生命周期、核对帧清单与排查性能瓶颈。执行前先用 `render batch --help` 核对当前参数。

## 准备编码器与常用命令

编码工具需要支持 `zscale` 滤镜和 `libx264` 的 `ffmpeg`，并配同版本 `ffprobe`。提交阶段会自动检查这两个工具的可用性。

```powershell
$ctl = './blenderctl.ps1'

# 提交批次并冻结输入（长镜头按实测帧耗时调整 --timeout）
& $ctl --jobs-dir $jobs --timeout 7200 --async render batch submit `
    --manifest $manifest --ffmpeg $ffmpeg --ffprobe $ffprobe

# 查询状态与限时等待（wait_seconds 取 0 到 55 之间）
& $ctl --jobs-dir $jobs render batch status $batchId
& $ctl --jobs-dir $jobs render batch wait $batchId --wait-seconds 30

# 暂停与续跑
& $ctl --jobs-dir $jobs render batch cancel $batchId
& $ctl --jobs-dir $jobs --async render batch resume $batchId
```

- **发行版选择**：新提交默认走标准批运行时；需要按镜头帧段校验 `SOURCE_V1` 原生相机切点时，在 `render batch` 前加 `--render-batch-release 0.3.1-dev`；需要沿用固定 `0.3.0` 运行时，加 `--render-batch-release 0.3.0`。控制命令（`status` / `wait` / `cancel` / `resume`）会自动按持久版本戳或可核验实现 SHA 选回原版本；老批次缺少版本证据时，查原提交记录后显式传入对应 `--render-batch-release`。
- **JSON 请求协议**：把命令写成 UTF-8 JSON 后用 `& $ctl --jobs-dir $jobs request $reqFile` 提交，保持与命令行完全一致的行为。

| `command` | `params` 字段 |
|---|---|
| `render.batch.submit` | `manifest`（清单路径）、`ffmpeg`、`ffprobe` |
| `render.batch.status` | `batch_id` |
| `render.batch.wait` | `batch_id`，可选整数 `wait_seconds`（0–55） |
| `render.batch.cancel` | `batch_id` |
| `render.batch.resume` | `batch_id` |

## 镜头清单 1.0 字段

清单文件使用 UTF-8 编码，包含以下根键与逐镜字段：

- **根键**：
  - `version`：固定写 `"1.0"`。
  - `backend`：本机写 `"local"`。
  - `shots`：按审片顺序排列的镜头数组。
  - `delivery`：`{"width": 1920, "height": 1080, "fps": [24, 1], "color": "SDR", "review_codec": "h264"}`。各源工程的有效帧率与相机画幅比例保持一致。
  - `cpu_threads`（可选）：取 1 至 8。同条件测速通过后可锁定，例如粒子喷泉预设使用 `8`。
  - `min_free_mb`（可选）：本机磁盘预留空间，默认 `4096` MiB。
- **单镜字段（`shots[]`）**：
  - `id`：镜头唯一编号，下游换片和审片目录都按它定位。
  - `project` 与 `expected_sha256`：已保存 `.blend` 的绝对路径与小写 SHA256。
  - `scene`、`view_layer`、`camera`：实取自源工程的场景名、视图层名与相机名。
  - `frame_start`、`frame_end`：首尾均包含在内的帧号。
  - `settings`：填 `"source"`，沿用源工程里定好的渲染设置。
  - `device`：默认锁定 GPU。Cycles 按 `render devices` 实查结果填写，例如 `{"backend": "OPTIX", "id": "..."}` 或同结构的 `CUDA` 后端。EEVEE 和 Workbench 写 `{"backend": "GRAPHICS"}`，由宿主图形上下文分配设备。匹配锁定的 CPU 渲染或明确进行 CPU 渲染恢复时，填写 `{"backend": "CPU"}`。
- **外部依赖与缓存**：
  - 普通贴图与资源：写 `resources: [{"path": "...", "expected_sha256": "..."}]`，`path` 相对 `.blend` 所在目录。
  - 受管几何或物理缓存：写 `cache_manifest: {"file": "...", "expected_sha256": "..."}`，回执必须绑定同一份源工程 SHA。若旧缓存回执因实现版本变化未通过核验，先在当前环境下重读副本、比对完整缓存清单并确认帧覆盖一致，再生成新回执；发现内容或帧段有差异时，先界定修改与重烘范围。

## 预检前先整理工程状态

批渲染预检会核验场景配置和依赖完整性。提交前先在工作副本上把下面几项整理干净，可以一次过检：

- 关闭未纳入本批的合成图或 VSE 条带（需要合成或剪辑的镜头走对应下游环节）。
- 确认像素纵横比为正方形、关闭渲染区域裁剪（Border Crop）、关闭多视图立体输出。
- 保持单镜对应单一活动视图层，确保相机时间线标记与镜头表一致。

## 状态文件、暂停续跑与帧复核

CLI 与 Blender 侧栏「渲染批次」面板共用批次目录下的 `status.json`。面板里填入提交返回的 `artifacts.batch_directory`，就能直接查看逐镜预览与终稿计数（两者独立统计，各自算满本镜总帧数）。

- **暂停与续跑**：`cancel` 发送暂停信号后，等状态明确落到 `paused` 再查帧和续跑。`resume` 会校验原发行版和冻结的 Blender 路径，保留并复用所有已验好帧，只补算缺帧与坏帧。
- **失败占位**：某镜出错时，整组审片记录的 `slots` 会标出每镜位置与时长，失败镜标记为 `placeholder`，表示当前组片为过渡审看版；待该镜补齐后重新生成正式组片。
- **帧清单与日志位置**：
  - 单镜已验帧清单：`shots/s-<镜头ID>/preview-frames.json` 与 `shots/s-<镜头ID>/final-frames.json`，记录逐帧路径、SHA256、`state`、`missing_frames` 与 `attempt_errors`（早期旧清单字段名为 `errors`）。
  - 底层单次尝试帧域：`j/<作业ID>/pipeline-report.json`，对照 `status.json` 里的尝试 ID 即可查明某次尝试实际渲染的帧段。
- **有效性核验**：判断缺坏帧时，同时核对源工程、缓存、镜头场景、实际设置、帧索引、独立解码结果与文件哈希，确认无误再计为已验帧。

## 性能调优与预设沉淀

测速时同时记录端到端墙钟时间和渲染器内部耗时。GPU 批次偏慢时，优先排查四项：CPU 线程数、CPU 降噪耗时、缓存校验开销与场景初始化时间。

Cycles 的渲染设备与降噪设备分别核对。采用 `settings: "source"` 时，先在工作副本确认 `cycles.denoiser` 与 `cycles.denoising_use_gpu`，再冻结工程 SHA256。试渲时对照报告中的设备与降噪设置回读，结合渲染、降噪阶段的日志及 GPU 监控确认实际路径和显存峰值。设置回读只证明配置生效，监控缺失时注明证据范围。

要沉淀成新的可复用预设时，在同一片段、相同硬件与设置下多次测速，并打开原尺寸终稿和连续播放视频对照画质，经用户认可后再把预设写进 `presets/` 目录。

### Linux 本地 CPU 帧序列（预览功能，不等价于完整影片）
需要发行包中的 `batch_cli.py`、便携版原生 Blender、Python + Pillow，以及可用的 bubblewrap
用户/PID/挂载命名空间。先核 `render batch submit --help`。仅对允许真实渲染的项目显式指定
`--linux-frames-only --linux-job-id <16位十六进制>`；变更通知和进度通过同一个 jobs-dir 的
`status/wait/cancel/resume` 取得。源工程相对依赖各自列出 SHA，不导入其他设备上的缓存。
绑定过的帧与收据同时出现才算该帧提交，不能把单独的 frame.png、预检成功或合成测试图当成实渲交付。
仅支持 CPU 帧序列；H.264、失败占位、GPU、后台提交和实际画质单独验收。

有本地编码预算和渲染授权时，可将 `--linux-frames-only` 换成 `--linux-cpu-review`，并填写
`--ffmpeg`、`--ffprobe` 的规范绝对路径。短批（总正式帧 ≤128、每次编码 PNG 总额 ≤256 MiB）
会用单独的隔离子进程生成各镜及全片审片，复核 24 fps 时间戳、H.264 / SDR BT.709 和全视频解码。
审片路径从回执的 review 字段取。超限、缺帧或工具不匹配时保留帧，不出伪占位、不报告完整交付。
同一 jobs-dir 同时只接待一个 CPU 帧作业；另一作业发现执行槽已占用会立即报冲突并保留已冻结输入，
等当前批次结束再 resume，不会悄悄进入无上限的后台队列。
