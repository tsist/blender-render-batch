# NativeShot kernel

The Windows x64 worker receives binary commands over standard input and returns
frames through named shared memory. Launch it through the renderer integration.
It reads all four SPIR-V modules beside its executable. Use trusted local inputs.

## Layout

Each runnable worker directory contains six files. The two versions share
`gather.dll`, `shade.spv` and `shadow.vert.spv`. When working from a distribution
that stores the shared files only in `bin`, copy those three into a fresh
directory alongside the three files from `textured` to stage the UV worker.

| Output | NativeShot/1 (`bin`) | NativeShot/2 (`textured`) |
| --- | --- | --- |
| `atelier.exe` | `atelier.cpp`, `dye.inl` | `textured/atelier.cpp` |
| `geometry.vert.spv` | `geometry.vert` | `textured/geometry.vert` |
| `geometry.frag.spv` | `geometry.frag`, `grade.glsl` | `textured/geometry.frag` |
| `gather.dll` | `gather.cpp` | same |
| `shade.spv` | `shade.comp` | same |
| `shadow.vert.spv` | `shadow.vert` | same |

The first worker accepts the material grading block. The second validates an
RGBA8 atlas and varies the coverage sample across accumulation passes. Its
geometry shaders implement UV repeat, bilinear sampling in linear color,
alpha clipping at 0.5, sampled alpha coverage and double-sided surfaces.
The capture format allows 1 to 64 textures with each side at most 8192 pixels
and a combined limit of 120 MiB including the directory.

## Runtime requirements

Both workers select an NVIDIA Vulkan 1.3 device, preferring a device whose name
contains `5080 Laptop` if present. The device must provide a graphics + compute
queue, dynamic rendering, synchronization2, maintenance4, extended storage
image formats and the storage limits checked in `Core::start`. There is no CPU
fallback. Leave `WORK_DIRECT` and `PULSE_STATS` unset for normal operation.
Direct display import additionally requires `VK_EXT_external_memory_host`.

The two executables and the helper DLL import only `KERNEL32.dll` statically.
Each executable loads the system Vulkan loader `vulkan-1.dll` from System32.
The helper exports `gather` and `crc_copy`. The latter checks for SSE4.2.
The MSVC runtime is linked statically with `/MT`. No SDK, Vulkan loader,
graphics driver or external runtime DLL is shipped here.

## Build and check

From this source directory in an **x64 Visual Studio developer shell**, use
Python 3.11 or newer, MSVC with C++20 support, the Windows SDK, and Vulkan
headers plus `glslc.exe` and `spirv-val.exe`. The Python scripts use only the
standard library. No Blender process, GPU, network access or scene is needed.

The reference build used MSVC tools 14.51.36231, linker 14.51.36260.0 and the
Windows Android NDK r27c distribution for headers and shader tools only.
Its shader compiler reports shaderc v2022.3 and SPIRV-Tools v2022.4.
Set `ANDROID_NDK_ROOT` to the NDK root and run in PowerShell.

```powershell
python -B verify.py
python -B build.py ..\rebuilt --ndk "$env:ANDROID_NDK_ROOT"
python -B verify.py ..\rebuilt
```

Alternatively, with `VULKAN_SDK` set to a Windows Vulkan SDK containing the
required headers and tools, run `python -B build.py ..\sdk-build`. Different
tool versions can change the output. The SDK alternative has not been
byte-compared with the reference build.

The destination must be new. Both `bin` and `textured` are built in full
from the supplied source. The compiler targets Vulkan 1.2 SPIR-V and the
validator checks each module against Vulkan 1.3. A shader target of 1.2 does
not lower the worker's Vulkan 1.3 runtime requirement.

`verify.py` first checks the exact bundled program IDs. With a build directory
it additionally compares every rebuilt byte, allowing only the two MSVC time
fields in each PE file to vary. It never modifies files. To check release files
stored elsewhere use `--release PATH` with the parent of `bin` and `textured`.
The program ID hashes the concatenated lowercase ASCII SHA-256 hex digests in
the file order defined by `FILES` in `build.py`. This checks byte identity,
not publisher authentication. A rebuilt PE with a new timestamp produces a
different ID. Keep the original binaries for frozen shots bound to release IDs.
For a custom build, review its two printed IDs, update the matching integration
constants together and capture new shots.
