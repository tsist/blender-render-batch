---
name: blender-render-batch
description: 按镜头表提交和监控 Blender 多镜头批渲染，先试渲代表帧或连续短段，再输出逐帧原图与 H.264 审片，并在单镜失败时隔离占位与续跑补算。用于已保存工程的多镜头渲染、自研渲染器冻结清单、静帧与审片校验、断点续跑及 Colab 批渲染。
metadata:
  version: "1.0.0"
---

# Blender 多镜头批渲染

[Windows 版插件](../../packages/render-batch-1.0.0-native-cg.zip)适用于配有完整渲染运行时的 Blender 5.3。仓库根目录的便携命令行处理常规场景，支持 1920×1080、24 fps 的 PNG 与 H.264 审片。自研渲染、多层 EXR、设备查询和下文的扩展取片命令需要对应的完整项目环境。Linux 使用[本地 CPU 短批说明](../../README.md)，保留其设备和场景限制。

本技能负责把定稿的场景和镜头表稳定算成逐帧原图、单镜与整组 H.264 审片，并在出现缺坏帧时做隔离占位与单镜续跑，属于 [渲染与风格化部门](https://github.com/tsist/blender-ai-workflow/blob/main/skills/blender-work-methodology/references/departments/render.md)。普通静帧或单段测试可直接用 `blenderctl.ps1 render run`，多镜头成组出片按本手册执行。

## 怎么做

### 自研渲染器的冻结镜头

在 Windows 的 Blender 5.3 中，进入 3D 视图侧栏「渲染批次」，在「批次管理」选支持自研镜头的项目 `blenderctl.ps1`。选择「自研渲染器」，指定已经冻结的批次 JSON，再提交后台批渲。此模式从清单读取机位、灯光、帧段和交付设置，保留当前工程与手调。若界面缺少该选项，检查已启用的插件实际构建。同为 1.0.0 的早期包只提供普通场景入口。

- 使用本地 1.0 清单，包含 1 到 32 个自研镜头，`settings` 可取 `encore`、`dye` 或 `native_shot`。每镜提供已冻结索引 JSON 的绝对路径、对应的 `expected_sha256` 和所需资源。普通 `.blend` 场景另建批次。清单来自可信的本机工作目录，渲染程序与冻结时的版本须匹配。
- 首次提交先用代表帧。确认批次状态为 `completed`，逐镜核查输出、帧清单和交接记录。用 `render batch-artifact --kind final` 配合批次目录和镜头编号校验文件及解码结果。查单帧 Dye 用 `final` 取 PNG，纯静帧批次没有整组视频。混合批次的审片仅编排视频，Native Shot 即使只算一帧也可交付 MP4。
- 输入未改时以原批次号续跑。换灯、换源文件或更换渲染程序后，重新冻结并提交新批次。保留旧批次直至新交付验证完成。
### 1. 查清入口、设备与上游文件

动手前先查当前命令和可用发行版，省去凭记忆猜参数的麻烦。

```powershell
$ctl = './blenderctl.ps1'
# 仓库自带便携启动器和完整项目均可查此命令
& $ctl render batch --help
# 以下两个命令仅适用于完整项目的启动器
& $ctl discover --product render-batch
& $ctl render devices
```

拿到上游交来的已保存 `.blend` 副本后，核对四件事：交片顺序与镜头表（场景、视图层、相机、首末帧）、分辨率与帧率、外部贴图路径与 SHA256、已烘焙的物理或几何缓存回执。源工程带有原生相机时间线标记时，先按镜头表展开明确每镜机位。

默认在本机渲染。用户明确要求在 Colab 正式出片时，默认选 NVIDIA L4 或经实渲验证的更高档 GPU，并配高 RAM 运行时。按 [Colab 远端批渲染指南](references/colab.md) 核验实机并试渲通过后提交整组，所需规格不可分配时禁止静默降级到标准 T4。

**Windows 完整项目的新批次默认用 GPU 完成渲染。** Cycles 从 `render devices` 的检测结果中显式选取当前运行时支持的 GPU 后端及设备 ID。EEVEE 和 Workbench 沿用宿主 `GRAPHICS` 图形路径。只有需要匹配已锁定的 CPU 渲染或降噪设置，或确认 GPU 路径故障并选定 CPU 恢复方案时，才显式使用 CPU 并记录原因。设备失效时按失败镜处理，禁止静默回退 CPU 或切换降噪算法。 面板的 Cycles 设备设置只应用到批次副本。「沿用场景」保留原设备和降噪选择。Linux 短批只走已明确选择的 CPU 路径。

### 2. 按风险先试渲，再锁清单

整批开算前先做小范围试渲，把曝光、噪点、缓存和描边问题挡在正式耗时之前。

- **静态或缓动镜头**：抽一两张代表帧跑单帧试渲，确认构图、曝光和贴图完整。
- **运镜、物理模拟或三渲二描边镜头**：跑一小段连续帧，连播检查闪烁、布料跳帧和轮廓线稳定度。
- **Cycles 降噪已启用**：优先验证在 GPU 上运行原降噪算法。固定采样和降噪输入，在原尺寸对比同一代表帧，动画再对比同一短段。确认细节与时序稳定，核对实际设备和峰值显存有余量后，再在工作副本锁定该设置。设备枚举只确认检测结果，试渲要结合实际日志与设备监控核实。

画面和速度确认过关后，编写 UTF-8 镜头清单（`manifest.json`），逐镜锁定源工程路径、SHA256、机位、帧段、缓存回执与真实设备 ID。若硬件、引擎与负载符合 [粒子喷泉 OptiX 8 线程预设](presets/particle-fountain-optix-8-threads-v1.json) 的条件，在清单里写入 `cpu_threads: 8` 随批次锁定；换了显卡、降噪器或场景复杂度明显变化时，先同条件测一小段再定线程数。

### 3. 提交批次并用 wait 盯进度

为本次任务建独立的 `--jobs-dir`，准备好带 `zscale` 和 `libx264` 的 `ffmpeg` 与同版本 `ffprobe`，提交并冻结输入。

```powershell
# 默认发行版提交新批次
& $ctl --jobs-dir $jobs --timeout 7200 --async render batch submit `
    --manifest $manifest --ffmpeg $ffmpeg --ffprobe $ffprobe

# 完整版可按需用全局 --edition render-batch@1.0.0-rc2 选择多层 EXR 运行时

# 查状态与等待阶段性进展（wait_seconds 范围 0-55）
& $ctl --jobs-dir $jobs render batch status $batchId
& $ctl --jobs-dir $jobs render batch wait $batchId --wait-seconds 30
```

使用完整项目时，自动化脚本也可以把同一套动作写成 UTF-8 JSON，经 `& $ctl --jobs-dir $jobs request $reqFile` 调用 `render.batch.submit`、`render.batch.status`、`render.batch.wait`、`render.batch.cancel` 或 `render.batch.resume`。

普通场景批次通过预检后，先输出低分辨率整段预览，再自动接着算终稿。`wait` 单次最多等 55 秒，到点仍在跑就用同一个 `$batchId` 接着等。Blender 3D 视图侧栏「渲染批次」读取同一份状态目录，两边进度实时一致。

### 4. 失败镜隔离占位与单镜续跑

整组渲染时，单个镜头失败会影响不到其他独立镜头。其余镜头照常跑完，系统会在整组审片里用占位段（`placeholder`）保住失败镜头的原位置与时长，方便先审整体节奏。

需要暂停腾出算力或排查问题时，按下面步骤安全接续：

1. 对原批次执行 `& $ctl --jobs-dir $jobs render batch cancel $batchId`，等状态落到 `paused` 再动下一步。
2. 检查批次目录下 `shots/s-<镜头ID>/preview-frames.json` 与 `final-frames.json`，核对已验帧的路径、解码结果与哈希，同时看 `attempt_errors` 和底层作业日志定位失败原因。
3. 排除故障后，使用原启动器、原作业目录和批次号执行 `& $ctl --jobs-dir $jobs --async render batch resume $batchId`。先核对已有帧，再补缺帧或重新编码。
4. 若需要修改源工程内容、缓存或渲染预设，在保存新副本后另起新批次提交，保持每个批次与输入指纹一一对应。同一镜头已有锁定输出时，补帧须沿用原降噪算法与执行设备设置。确需改动时，在新批次重算整镜，避免在一镜内混用两套降噪结果。

本地清单字段、预检规则和状态细节见 [本地批渲染清单、命令与状态细则](references/local-1.0.md)。

### 5. 找回产物并核验画面

便携环境读取 `render batch status` 返回的镜头路径和状态。以下命令使用完整项目启动器。拿到旧工程或刚完工的批次，用 `render batch-panel` 找回批次目录和成片记录，用 `render batch-artifact` 做无播放器解码核验。

```powershell
# 按已保存 .blend 路径扫描历史或当前批次
& $ctl --jobs-dir $jobs render batch-panel --operation scan-project --project $blendPath

# 读取整组审片、单镜终稿或面板恢复日志
& $ctl --jobs-dir $jobs render batch-panel --operation review --batch-directory $batchDir
& $ctl --jobs-dir $jobs render batch-panel --operation final --batch-directory $batchDir --shot-id $shotId
& $ctl --jobs-dir $jobs render batch-panel --operation cli-log --batch-directory $batchDir

# 校验并解码已发布的审片或终稿产物
& $ctl render batch-artifact --batch-directory $batchDir --kind review --batch-id $batchId
& $ctl render batch-artifact --batch-directory $batchDir --kind final --batch-id $batchId --shot-id $shotId
```

视频通过解码核验后，按正常速度播放单镜与整组 H.264 审片，查闪烁、拖影、色彩标记（SDR BT.709）和切点衔接；再打开原尺寸终稿 PNG，放大检查细粒子、高光与轮廓边缘。

## 交给下游

- **交付内容**：按镜头顺序排列的逐帧无损原图、单镜与整组 H.264 审片视频、帧清单（含逐帧路径与 SHA256），以及标明色彩空间、Alpha 方式、分层通道与帧段的批次状态记录。
- **交合成部门**：附上分层序列目录、通道清单与帧段说明，供合成节点直接接线。
- **交剪辑部门**：用 `render batch-panel --operation final --shot-id <ID>` 导出各镜成片路径与 SHA，供剪辑按稳定镜头 ID 原位换片。
- **交用户审看**：无需后期合成的成品镜头，核对完原图与审片后直接作为**审看②（最终帧）**交付拍板。

## 例子：三镜粒子动画提交、断点续跑与交剪辑

接到上游任务：把定稿的 `work/fountain/shots-v02.blend`（三段带原生相机切点的镜头，含已烘焙粒子缓存回执）算成 1080p 24 fps 序列与 H.264 审片，交剪辑原位换片。

1. 跑 `discover --product render-batch` 和 `render devices`，拿到本机 OptiX 设备 ID，核对工程 SHA256 与缓存回执一致。
2. 先对三个镜头各抽 1 帧加第 2 镜连续 8 帧做试渲，确认粒子曝光正常、无闪烁，并套用 `cpu_threads: 8`。
3. 写好 `manifest.json`，建 `work/audit/<batch>/`，加 `--render-batch-release 0.3.1-dev` 执行 `render batch submit`，拿到 `$batchId`。
4. 用 `render batch wait $batchId --wait-seconds 30` 跟踪进度。第 1 镜算完后临时需要腾出显卡，跑 `render batch cancel $batchId` 等状态变为 `paused`。
5. 空闲后用同一个 `--jobs-dir` 和 `$batchId` 执行 `render batch resume $batchId`。系统核对第 1 镜已验帧哈希后直接复用，接着补齐第 2、3 镜并生成整组审片。
6. 跑 `render batch-artifact` 校验解码、帧数和 BT.709 标记，人工看完审片与原尺寸 PNG 无误后，用 `render batch-panel --operation final` 导出三镜成片路径与 SHA，连同逐帧原图清单交给剪辑部门原位换片。

## 参考

- [本地批渲染清单、命令与状态细则](references/local-1.0.md)
- [Colab 远端批渲染与断线恢复](references/colab.md)
- [调度示例：粒子喷泉 OptiX 8 线程](presets/particle-fountain-optix-8-threads-v1.json)
- [版本证据、契约与历史验收索引](references/sources.md)
