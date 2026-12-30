# Native Shot 1.1.0 · 安装与第一张图 / Installation and first render

[下载 Windows x64 安装包 / Download the Windows x64 ZIP](https://github.com/tsist/blender-render-batch/releases/download/v1.1.0/render-batch-native-1.1.0.zip)

## 中文

准备 Windows x64、Blender 5.3 和支持 Vulkan 1.3 的 NVIDIA 显卡与驱动。渲染器还会检查设备功能和资源上限，无法自动转到 CPU。安装包内含批次面板、机器人示例、渲染内核、相应源码和技能副本。直接渲染无需配套工程、命令行、独立 Python 或 FFmpeg。

1. 在 Blender 的「编辑 → 偏好设置 → 获取扩展」中打开右上角菜单，选「从磁盘安装」。直接选 `render-batch-native-1.1.0.zip`，无需解压。确认已启用 Render Batch Workflow。
2. 在 3D 视图按 **N**，打开「渲染批次」，选「自研渲染器」。保持「使用旧版冻结清单」关闭。
3. 想试示例，点「新建机器人示例」或按 **F3** 搜索同名命令。Blender 会在当前文件里新建并切换到独立场景。按 **F12**，在 Render Result 中选「图像 → 另存为」。用顶部场景选择器切回原场景。
4. 想渲自己的场景，在面板点「渲染当前帧」，或在渲染属性中选 **Native Shot** 后按 **F12**。渲染动画前先在输出属性中设置帧段、文件格式和新输出目录，再按 **Ctrl+F12**。

「渲染当前帧」会将场景引擎切到 Native Shot。示例使用 Standard 视图变换。渲染属性中的 Native Shot 面板可设置每个像素沿每轴的采样数（「采样网格」1–8，默认 2）和「投影阴影」（仅透视相机）。

当前背景由内核绘制，固定不透明。透明贴图的投影按完整三角形计算。采样网格设为 4 时使用 32 个子样本。

技能为可选组件。另行解压 ZIP，将 `skills/blender-render-batch` 复制到 Agent 的技能目录。

### 示例能出图，自己的场景报错时

- 检查活动相机和可见几何体。支持透视或正交相机，聚光灯需要透视相机。最多 8 盏可见灯。点光源按场景中心指向灯的位置近似为方向光。
- 关闭渲染区域和多视图。按分辨率百分比换算后，宽高各为 16–4096 像素，总像素数不超过 4096 × 2160。先试 1920 × 1080、100%。
- 节点材质将原理化 BSDF 直接接到活动材质输出的表面。金属度和粗糙度用常量。基础色各通道取 0–1，或直接接图像纹理的颜色输出。Alpha 设为 1，或直连同一纹理的 Alpha。复杂着色节点不会完整还原。
- 贴图使用 8 位 sRGB、平直投影、重复延展、线性插值。矢量输入留空，网格需要活动渲染 UV。最多 64 个纹理槽，每边最多 8192 像素，解码后的 RGBA 图集连同索引合计不超过 120 MiB。

旧版冻结 JSON 需另备匹配的工程启动器，在「自研渲染器」下勾选「使用旧版冻结清单」。常规多镜头批次和 Linux 的要求见[仓库说明](https://github.com/tsist/blender-render-batch/tree/v1.1.0)。

## English

Use Blender 5.3 on Windows x64 with an NVIDIA GPU and driver supporting Vulkan 1.3. The renderer also checks device features and resource limits. There is no CPU fallback. The ZIP includes the batch panel, a robot demo, the rendering kernel, corresponding source and an agent skill. Direct rendering needs no companion project, CLI, separate Python installation or FFmpeg.

1. In **Edit → Preferences → Get Extensions**, open the top-right menu and choose **Install from Disk**. Select `render-batch-native-1.1.0.zip` without extracting it. Check that Render Batch Workflow is enabled.
2. In the 3D Viewport press **N**, open **渲染批次** (Render Batch) and select **自研渲染器** (Native renderer). Leave **使用旧版冻结清单** (legacy manifest) off.
3. For the demo, click **新建机器人示例** (New robot demo) or search for that Chinese label with **F3**. Blender creates and switches to a separate scene in the current file. Press **F12**. In Render Result choose **Image → Save As**. Use the scene selector to return to your original scene.
4. For your own scene, click **渲染当前帧** (Render current frame) or select **Native Shot** in Render Properties and press **F12**. For animation, set the frame range, file format and a fresh output directory in Output Properties before pressing **Ctrl+F12**.

**渲染当前帧** switches the scene engine to Native Shot. The demo uses the Standard view transform. In Render Properties, the Native Shot panel offers **采样网格** (samples per pixel along each axis, 1–8, default 2) and **投影阴影** (projected shadows, perspective only).

The worker draws an opaque procedural background. Texture cutouts cast full-triangle shadows. Grid 4 uses 32 samples.

The skill is optional. Extract a separate ZIP copy and copy `skills/blender-render-batch` into your agent’s skills directory.

### If the demo works but your scene fails

- Check the active camera and visible geometry. Use perspective or orthographic projection. Spotlights require perspective. Use up to eight visible lights. Point lights are approximated by a direction from the scene bounds center to each light.
- Turn off Render Region and Multi-View. At the chosen resolution percentage, each side must be 16–4096 pixels and the total must be at most 4096 × 2160 pixels. Start with 1920 × 1080 at 100%.
- For node materials, connect Principled BSDF directly to the active Material Output surface. Keep Metallic and Roughness constant. Use Base Color values in the 0–1 range or connect Image Texture Color directly. Set Alpha to 1 or connect Alpha from that same image. Complex shader graphs are outside this material model.
- Use 8-bit sRGB images with Flat projection, Repeat extension and Linear interpolation. Leave Vector unconnected and set an active render UV map. The atlas allows 64 texture slots, up to 8192 pixels per side and 120 MiB total including decoded RGBA pixels and the index.

Legacy frozen JSON requires a matching project launcher. Enable **使用旧版冻结清单** under **自研渲染器** only for that workflow. See the [repository guide](https://github.com/tsist/blender-render-batch/tree/v1.1.0) for ordinary shot batches and Linux.
