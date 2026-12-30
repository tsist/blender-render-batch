# Source notice / 源码说明

Blender Render Batch incorporates the render batch workflow and supporting code from [blenderctl](https://github.com/tsist/blenderctl). The bundled runtime retains the original module notices. This distribution includes the extension, its Native Shot rendering code and corresponding source under GPL-3.0-or-later. See [LICENSE](LICENSE).

In the extension, `native_shot/kernel/src/BUILD.md` explains how to build and check the Windows workers, helper library and shaders. The [repository copy](https://github.com/tsist/blender-render-batch/blob/v1.1.0/runtime/tools/render_batch_workflow_addon/native_shot/kernel/src/BUILD.md) also lists device requirements. The robot example and portable demo generate original procedural scenes.

Blender, GPU drivers and the system Vulkan loader are supplied separately. FFmpeg and FFprobe are external tools for the optional review workflows. The release ZIP renders the current Blender scene independently. Legacy frozen batches require a separate compatible project launcher.

本项目保留了 [blenderctl](https://github.com/tsist/blenderctl) 批渲染相关模块的原有声明。扩展、Native Shot 渲染代码及对应源码按 GPL-3.0-or-later 发布。扩展目录下的 `native_shot/kernel/src/BUILD.md` 说明如何构建和检查 Windows 渲染程序、辅助库与着色器。机器人示例和便携版示例均以程序生成原创场景。

Blender、显卡驱动和系统 Vulkan 加载器需由运行环境提供。直接渲染当前场景无需另配启动器和编码工具。旧版冻结批次需要匹配的工程启动器，批处理审片流程另需 FFmpeg 和 FFprobe。
