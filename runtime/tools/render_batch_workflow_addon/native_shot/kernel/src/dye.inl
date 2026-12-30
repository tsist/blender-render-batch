// Core extension. Layout 9 is an immutable-sized, fragment-only SSBO.
// All opcodes are serialized, with a completed fence before accepting another
// command. HOST_COHERENT writes are visible at the next queue submission.
static constexpr U dyeBytes=128*vec4Bytes;
static_assert(sizeof(float)==4 && dyeBytes==2048);
std::array<float,dyeBytes/sizeof(float)> dyeInput{};
Buffer dye{};

void setupDye() {
    buffer(dye,dyeBytes,VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    memcpy(dye.map,dyeInput.data(),dyeBytes);
    bindStorage(9,dye,dyeBytes);
}

void readDye() {
    decltype(dyeInput) next;
    readExact(next.data(),dyeBytes);
    for(float x:next)
        check(std::isfinite(x) && std::abs(x)<=65536.f,"invalid material block");
    // Compare the CPU shadow, never the write-combined mapping. The exact
    // bytes matter if a fragment uses sign bits or integer-valued flags.
    if(!memcmp(next.data(),dyeInput.data(),dyeBytes))return;
    dyeInput=next;
    memcpy(dye.map,dyeInput.data(),dyeBytes);
    // Only the fragment shader consumes dye. Geometry, light transforms and
    // opaque caster coverage used by shadow.vert remain unchanged.
    rasterValid=filmValid=false;
}
