// Silk Light. Single-slot renderer: the host must consume the mapped bytes before
// issuing the next request. Every reply is emitted *after* the corresponding work.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define VK_NO_PROTOTYPES
#include <windows.h>
#include <vulkan/vulkan_core.h>
#include <fcntl.h>
#include <io.h>
#include <share.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

using U = uint32_t;
using Words = std::vector<U>;
using Clock = std::chrono::steady_clock;
static constexpr U shaderLimit = 4u << 20;
static void check(bool ok, std::string what) {
    if (!ok) throw std::runtime_error(what);
}
#define VK(expr) do { VkResult r_=(expr); if(r_!=VK_SUCCESS) throw std::runtime_error(#expr ": Vulkan " + std::to_string(r_)); } while(0)

#define API(X) \
 X(CreateInstance) X(DestroyInstance) X(EnumeratePhysicalDevices) X(GetPhysicalDeviceProperties) \
 X(GetPhysicalDeviceFeatures2) X(GetPhysicalDeviceMemoryProperties) X(GetPhysicalDeviceQueueFamilyProperties) \
 X(GetPhysicalDeviceFormatProperties2) X(CreateSampler) X(DestroySampler) \
 X(GetPhysicalDeviceFormatProperties) X(CreateDevice) X(DestroyDevice) X(GetDeviceQueue) X(DeviceWaitIdle) \
 X(CreateBuffer) X(DestroyBuffer) X(GetBufferMemoryRequirements) X(BindBufferMemory) X(AllocateMemory) \
 X(FreeMemory) X(MapMemory) X(UnmapMemory) X(CreateImage) X(DestroyImage) X(GetImageMemoryRequirements) \
 X(BindImageMemory) X(CreateImageView) X(DestroyImageView) X(CreateDescriptorPool) X(DestroyDescriptorPool) \
 X(CreateDescriptorSetLayout) X(DestroyDescriptorSetLayout) X(AllocateDescriptorSets) X(UpdateDescriptorSets) \
 X(CreatePipelineLayout) X(DestroyPipelineLayout) X(CreateShaderModule) X(DestroyShaderModule) \
 X(CreateGraphicsPipelines) X(CreateComputePipelines) X(DestroyPipeline) X(CreateCommandPool) X(DestroyCommandPool) \
 X(AllocateCommandBuffers) X(ResetCommandBuffer) X(BeginCommandBuffer) X(EndCommandBuffer) X(CreateFence) \
 X(DestroyFence) X(ResetFences) X(CmdPipelineBarrier2) X(CmdBeginRendering) X(CmdEndRendering) \
 X(CmdBindPipeline) X(CmdBindDescriptorSets) X(CmdBindVertexBuffers) X(CmdPushConstants) X(CmdDraw) \
 X(CmdSetScissor) X(CmdDispatch) X(CmdCopyImage) X(CmdCopyImageToBuffer) X(CmdCopyBuffer) X(QueueSubmit) X(WaitForFences)
#define TIMING_API(X) X(CreateQueryPool) X(DestroyQueryPool) X(CmdResetQueryPool) X(CmdWriteTimestamp2) X(GetQueryPoolResults)
#define IMPORT_API(X) X(GetDeviceProcAddr) X(EnumerateDeviceExtensionProperties) X(GetPhysicalDeviceProperties2) \
 X(GetPhysicalDeviceExternalBufferProperties) X(GetBufferMemoryRequirements2)
#define DECL(n) static PFN_vk##n vk##n;
API(DECL)
TIMING_API(DECL)
IMPORT_API(DECL)
static bool requestDirect() {
    wchar_t option[2]{};
    const DWORD len=GetEnvironmentVariableW(L"WORK_DIRECT",option,2);
    if(!len)return false;
    check(len==1 && (option[0]==L'0'||option[0]==L'1'),"WORK_DIRECT must be 0 or 1");
    return option[0]==L'1';
}
static void loadVulkan(bool direct) {
    HMODULE loader = LoadLibraryExW(L"vulkan-1.dll",nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);
    check(loader != nullptr,"system Vulkan runtime missing");
#define LOAD(n) vk##n = reinterpret_cast<PFN_vk##n>(GetProcAddress(loader,"vk" #n)); check(vk##n!=nullptr, "missing vk" #n);
    API(LOAD)
    if(direct) {
        IMPORT_API(LOAD)
    }
    if(GetEnvironmentVariableW(L"PULSE_STATS",nullptr,0)>1) {
        TIMING_API(LOAD)
    }
}

// R, Z, single A and complete B submissions. Host times are sequential, GPU time overlaps the submit and
// fence regions. The clock origin is MSVC steady_clock (Windows QPC).
struct Sample {
    U sequence;
    char op;
    bool raster,direct;
    size_t bytes;
    Clock::time_point start,recorded,submitted,waited,copied,done;
    double gpu;
};
static double ms(Clock::time_point a,Clock::time_point b) {
    return std::chrono::duration<double,std::milli>(b-a).count();
}
struct Stats {
    FILE* file=nullptr;
    std::vector<Sample> rows;
    void open() {
        DWORD n=GetEnvironmentVariableW(L"PULSE_STATS",nullptr,0);
        if(n<=1)return;
        std::vector<wchar_t> path(n);
        check(GetEnvironmentVariableW(L"PULSE_STATS",path.data(),n)==n-1,"invalid PULSE_STATS");
        // A new viewport can follow a closed one in the same Blender session.
        // Never truncate earlier rows. Use a dedicated path per trial.
        file=_wfsopen(path.data(),L"ab",_SH_DENYWR);
        check(file!=nullptr,"cannot append PULSE_STATS");
        rows.reserve(2048);
    }
    bool flush() {
        if(!file||rows.empty())return true;
        bool ok=true;
        for(const auto& s:rows) {
            const auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(s.start.time_since_epoch()).count();
            if(fprintf(file,
                "{\"pid\":%lu,\"sequence\":%u,\"op\":\"%c\",\"raster\":%s,\"bytes\":%zu,\"start_ns\":%lld,"
                "\"record_ms\":%.6f,\"submit_ms\":%.6f,\"fence_ms\":%.6f,\"memcpy_ms\":%.6f,"
                "\"query_ms\":%.6f,\"gpu_ms\":%.6f,\"worker_ms\":%.6f,\"direct\":%s}\n",
                GetCurrentProcessId(),s.sequence,s.op,s.raster?"true":"false",s.bytes,ns,
                ms(s.start,s.recorded),ms(s.recorded,s.submitted),ms(s.submitted,s.waited),
                ms(s.waited,s.copied),ms(s.copied,s.done),s.gpu,ms(s.start,s.done),s.direct?"true":"false")<0) {
                ok=false;break;
            }
        }
        rows.clear();
        return fflush(file)==0 && ok;
    }
    ~Stats() {
        if(file) {
            if(!flush())fprintf(stderr,"Pulse stats flush failed\n");
            fclose(file);
        }
    }
};

static void readExact(void* p, size_t length) {
    check(!length || fread(p,1,length,stdin)==length,"truncated request");
}
static U readU() {
    U n; readExact(&n,sizeof(n)); return n;
}
static U dimension(const char* a) {
    U n{}; const char* e=a+strlen(a);
    auto v=std::from_chars(a,e,n);
    check(v.ec==std::errc() && v.ptr==e && n>=1 && n<=4096,"resolution outside 1..4096");
    return n;
}
static Words source(const char* name) {
    wchar_t exe[32768];
    DWORD len=GetModuleFileNameW(nullptr,exe,32768);
    check(len>0 && len<32768,"cannot find executable");
    std::ifstream f(std::filesystem::path(exe).parent_path()/name,std::ios::ate|std::ios::binary);
    auto bytes=static_cast<std::streamoff>(f.tellg());
    check(bytes>=20 && bytes<=shaderLimit && bytes%4==0,std::string("missing or invalid ")+name);
    Words data(size_t(bytes)/4);
    check(bool(f.seekg(0).read(reinterpret_cast<char*>(data.data()),bytes)),name);
    return data;
}
// Reject bad framing and wrong stages without disturbing the current pipeline.
// This is not a SPIR-V validator. Only supply trusted modules with the agreed ABI.
static bool entry(const Words& code, U model) {
    if(code.size()<10 || code[0]!=0x07230203 || code[1]>0x10600 || !code[3] || code[4]) return false;
    bool main=false;
    for(size_t p=5; p<code.size();) {
        U size=code[p]>>16, op=code[p]&65535u;
        if(!size || size>code.size()-p) return false;
        if(op==15 && size>=5 && code[p+1]==model &&
           !memcmp(&code[p+3],"main",5)) main=true;
        p+=size;
    }
    return main;
}
struct Buffer { VkBuffer handle{}; VkDeviceMemory mem{}; void* map{}; size_t size{}; };
struct Image {
    VkImage handle{};
    VkDeviceMemory mem{};
    VkImageView view{};
    VkImageSubresourceRange range{};
    VkFormat fmt{};
};
struct Push { float v[32]; };
struct BatchItem { Push push; float inverse[16]; };
static_assert(sizeof(BatchItem)==192 && sizeof(Push)==128);
static constexpr U maxBatch=128;
static constexpr VkShaderStageFlags pushStages=VK_SHADER_STAGE_VERTEX_BIT|VK_SHADER_STAGE_COMPUTE_BIT;
struct Core {
    VkExtent2D extent{};
    HANDLE shared{};
    void* output{};
    HANDLE channel{};
    void* display{};
    static constexpr size_t header=2048;
    static constexpr auto hostType=VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT;
    static constexpr auto hostExt=VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME;
    Buffer imported;
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkPhysicalDeviceProperties props{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkDevice dev{};
    VkQueue queue{};
    U family{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkFence fence{};
    Stats stats;
    VkQueryPool timers{};
    uint64_t timestampMask{};
    VkDescriptorPool descPool{};
    VkDescriptorSetLayout dsl{};
    VkDescriptorSet set{};
    VkPipelineLayout layout{};
    VkPipeline geometry{}, shade{}, shadowPipeline{};
    Image rgb, nd, depth, target, underRgb, underNd, shadow;
    VkExtent2D shadowSize{2048,2048};
    static constexpr auto shadowReadLayout=VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;
    VkSampler shadowSampler{};
    static constexpr U shadowCount=9; // key, then eight stage lights
    struct Bounds {
        std::array<float,3> lo{},hi{};
        bool set=false;
        void include(float x,float y,float z) {
            std::array<float,3> p{x,y,z};
            if(!set){lo=hi=p; set=true; return;}
            for(U k=0;k<3;++k) {
                lo[k]=std::min(lo[k],p[k]);
                hi[k]=std::max(hi[k],p[k]);
            }
        }
        void merge(const Bounds& b) {
            if(!b.set)return;
            include(b.lo[0],b.lo[1],b.lo[2]);
            include(b.hi[0],b.hi[1],b.hi[2]);
        }
    };
    uint64_t regionDraws=0,regionPixels=0;
    struct ShadowLayer {
        VkImageView view{};
        bool initialized=false, valid=false;
        Push key{};
        uint64_t draws=0;
        Bounds dirty{};
    };
    std::array<ShadowLayer,shadowCount> layers{};
    Buffer vertices, staging, textures, params, film;
    static constexpr U vec4Bytes=4*sizeof(float), lightBytes=128*vec4Bytes, planes=8;
    std::array<float,lightBytes/sizeof(float)> lightInput{};
    bool lightBound=false;
    void readLights() {
        // L contains numeric FP32, including the integer-valued part masks.
        // Packed texture words travel separately through T.
        decltype(lightInput) next;
        readExact(next.data(),lightBytes);
        for(float value:next)if(!std::isfinite(value))throw std::runtime_error("nonfinite light block");
        const float lights=next[0], debug=next[112*4];
        check(lights>=0 && lights<=8 && lights==std::floor(lights),"invalid light count");
        check(debug>=0 && debug<=lights && debug==std::floor(debug),"invalid shadow preview index");
        lightInput=next;
        memcpy(params.map,lightInput.data(),lightBytes);
        lightBound=true;
    }
    // Never read back write-combined vertex memory to discover a change.
    // Keep the exact fields consumed by shadow.vert, not the whole material.
    struct CasterVertex {
        float x,y,z,part;
        bool operator==(const CasterVertex&) const = default;
    };
    static_assert(sizeof(CasterVertex)==16);
    std::unique_ptr<CasterVertex[]> casters;
    bool filmValid=false;
    U count{}, fringe{};

    void release(Buffer& b) {
        if (b.map) vkUnmapMemory(dev,b.mem);
        vkDestroyBuffer(dev,b.handle,nullptr);
        vkFreeMemory(dev,b.mem,nullptr);
        b={};
    }
    ~Core() {
        if(dev) {
            vkDeviceWaitIdle(dev);
            if(timers)vkDestroyQueryPool(dev,timers,nullptr);
            vkDestroyFence(dev,fence,nullptr);
            vkDestroyCommandPool(dev,pool,nullptr);
            vkDestroyPipeline(dev,shade,nullptr);
            vkDestroyPipeline(dev,geometry,nullptr);
            vkDestroyPipeline(dev,shadowPipeline,nullptr);
            vkDestroyPipelineLayout(dev,layout,nullptr);
            vkDestroyDescriptorPool(dev,descPool,nullptr);
            vkDestroyDescriptorSetLayout(dev,dsl,nullptr);
            vkDestroySampler(dev,shadowSampler,nullptr);
            for(auto& layer:layers)vkDestroyImageView(dev,layer.view,nullptr);
            for(Image* im:{&rgb,&nd,&depth,&target,&underRgb,&underNd,&shadow}) {
                vkDestroyImageView(dev,im->view,nullptr);
                vkDestroyImage(dev,im->handle,nullptr);
                vkFreeMemory(dev,im->mem,nullptr);
            }
            release(vertices);
            release(staging);
            // The mapped view belongs to Windows, not vkMapMemory. Release
            // Vulkan's reference before unmapping that view below.
            if(imported.handle)release(imported);
            release(textures);
            release(params);
            release(film);
            vkDestroyDevice(dev,nullptr);
        }
        if(instance) vkDestroyInstance(instance,nullptr);
        if(output) UnmapViewOfFile(output);
        if(shared) CloseHandle(shared);
        if(display) UnmapViewOfFile(display);
        if(channel) CloseHandle(channel);
    }

    void requireHostImport() {
        U n=0;
        VK(vkEnumerateDeviceExtensionProperties(gpu,nullptr,&n,nullptr));
        std::vector<VkExtensionProperties> exts(n);
        VK(vkEnumerateDeviceExtensionProperties(gpu,nullptr,&n,exts.data()));
        check(std::any_of(exts.begin(),exts.end(),[](const auto& v) {
                  return strcmp(v.extensionName,hostExt)==0;
              }),"WORK_DIRECT: VK_EXT_external_memory_host unavailable");
        VkPhysicalDeviceExternalBufferInfo info{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_BUFFER_INFO};
        info.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        info.handleType=hostType;
        VkExternalBufferProperties propsOut{VK_STRUCTURE_TYPE_EXTERNAL_BUFFER_PROPERTIES};
        vkGetPhysicalDeviceExternalBufferProperties(gpu,&info,&propsOut);
        const auto& p=propsOut.externalMemoryProperties;
        check((p.compatibleHandleTypes&hostType) && (p.externalMemoryFeatures&VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT),
              "WORK_DIRECT: HOST_ALLOCATION_EXT is not importable for TRANSFER_DST");
        check(!(p.externalMemoryFeatures&VK_EXTERNAL_MEMORY_FEATURE_DEDICATED_ONLY_BIT),
              "WORK_DIRECT: dedicated-only host import not supported");
    }

    void importDisplay(size_t capacity) {
        VkPhysicalDeviceExternalMemoryHostPropertiesEXT host{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_MEMORY_HOST_PROPERTIES_EXT};
        VkPhysicalDeviceProperties2 details{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2,&host};
        vkGetPhysicalDeviceProperties2(gpu,&details);
        const auto alignment=host.minImportedHostPointerAlignment;
        check(alignment && alignment<=capacity && uintptr_t(display)%alignment==0,
              "WORK_DIRECT: Windows view is not aligned to minImportedHostPointerAlignment");
        auto query=reinterpret_cast<PFN_vkGetMemoryHostPointerPropertiesEXT>(
            vkGetDeviceProcAddr(dev,"vkGetMemoryHostPointerPropertiesEXT"));
        check(query!=nullptr,"WORK_DIRECT: vkGetMemoryHostPointerPropertiesEXT unavailable");
        VkMemoryHostPointerPropertiesEXT ptr{VK_STRUCTURE_TYPE_MEMORY_HOST_POINTER_PROPERTIES_EXT};
        VK(query(dev,hostType,display,&ptr));

        // Import the aligned base, never the unaligned base+2048. Keep the
        // buffer tightly bounded to header+RGBA even with padded allocation.
        imported.size=header+staging.size;
        VkExternalMemoryBufferCreateInfo ext{VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO};
        ext.handleTypes=hostType;
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,&ext};
        bi.size=imported.size;
        bi.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        VK(vkCreateBuffer(dev,&bi,nullptr,&imported.handle));
        VkBufferMemoryRequirementsInfo2 ask{VK_STRUCTURE_TYPE_BUFFER_MEMORY_REQUIREMENTS_INFO_2};
        ask.buffer=imported.handle;
        VkMemoryDedicatedRequirements dedicated{VK_STRUCTURE_TYPE_MEMORY_DEDICATED_REQUIREMENTS};
        VkMemoryRequirements2 need{VK_STRUCTURE_TYPE_MEMORY_REQUIREMENTS_2,&dedicated};
        vkGetBufferMemoryRequirements2(dev,&ask,&need);
        check(!dedicated.requiresDedicatedAllocation,"WORK_DIRECT: buffer requires dedicated allocation");
        const auto& req=need.memoryRequirements;
        check(req.size>=imported.size && req.size<=capacity,"WORK_DIRECT: display buffer requirements exceed mapping");
        const auto allocSize=(req.size+alignment-1)/alignment*alignment;
        check(allocSize<=capacity,"WORK_DIRECT: padded import exceeds shared view");
        const U types=ptr.memoryTypeBits&req.memoryTypeBits;
        constexpr U coherent=VK_MEMORY_PROPERTY_HOST_COHERENT_BIT|VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
        U index=memory.memoryTypeCount;
        for(U mask:{U(coherent|VK_MEMORY_PROPERTY_HOST_CACHED_BIT),coherent}) {
            for(U i=0;i<memory.memoryTypeCount;++i) {
                if((types&(1u<<i)) && (memory.memoryTypes[i].propertyFlags&mask)==mask) {
                    index=i;
                    break;
                }
            }
            if(index<memory.memoryTypeCount)break;
        }
        if(index==memory.memoryTypeCount)
            throw std::runtime_error("WORK_DIRECT: no HOST_VISIBLE|HOST_COHERENT type for pointer bits "+
                std::to_string(ptr.memoryTypeBits)+" and buffer bits "+std::to_string(req.memoryTypeBits));
        VkImportMemoryHostPointerInfoEXT hostInfo{VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT};
        hostInfo.handleType=hostType;
        hostInfo.pHostPointer=display;
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,&hostInfo};
        ai.memoryTypeIndex=index;
        ai.allocationSize=allocSize;
        VK(vkAllocateMemory(dev,&ai,nullptr,&imported.mem));
        // Binding offset zero satisfies req.alignment. The image copy uses a
        // distinct byte offset into this buffer, aligned for RGBA8 texels.
        VK(vkBindBufferMemory(dev,imported.handle,imported.mem,0));
        fprintf(stderr,"WORK_DIRECT host allocation imported: type=%u alignment=%llu allocation=%llu payload=%zu\n",
                index,static_cast<unsigned long long>(alignment),static_cast<unsigned long long>(allocSize),staging.size);
    }

    void start(U w, U h, const char* mapName,const char* channelName,bool direct) {
        extent={w,h};
        shared=OpenFileMappingA(FILE_MAP_WRITE,FALSE,mapName);
        check(shared!=nullptr,"shared RGBA mapping not found");
        output=MapViewOfFile(shared,FILE_MAP_WRITE,0,0,size_t(w)*h*4);
        check(output!=nullptr,"RGBA mapping too small or inaccessible");
        size_t viewBytes=header+size_t(w)*h*4;
        if(channelName){
            channel=OpenFileMappingA(FILE_MAP_WRITE,FALSE,channelName);
            check(channel!=nullptr,"display mapping not found");
            if(direct)viewBytes=((viewBytes+65535)/65536+1)*65536;
            display=MapViewOfFile(channel,FILE_MAP_WRITE,0,0,viewBytes);
            check(display!=nullptr,direct?"WORK_DIRECT: padded display mapping too small or inaccessible":
                                         "display mapping too small or inaccessible");
        }
        VkApplicationInfo ai{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        ai.pApplicationName="Shadow Light"; ai.apiVersion=VK_API_VERSION_1_3;
        VkInstanceCreateInfo ii{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO}; ii.pApplicationInfo=&ai;
        VK(vkCreateInstance(&ii,nullptr,&instance));
        U n=0;
        VK(vkEnumeratePhysicalDevices(instance,&n,nullptr));
        std::vector<VkPhysicalDevice> cards(n);
        VK(vkEnumeratePhysicalDevices(instance,&n,cards.data()));
        for(auto card:cards) {
            vkGetPhysicalDeviceProperties(card,&props);
            if(props.vendorID==0x10de && props.apiVersion>=VK_API_VERSION_1_3) {
                gpu=card; if(strstr(props.deviceName,"5080 Laptop")) break;
            }
        }
        check(gpu!=nullptr,"NVIDIA Vulkan 1.3 device required");
        vkGetPhysicalDeviceProperties(gpu,&props);
        if(direct)requireHostImport();
        check(props.limits.maxPerStageDescriptorStorageImages>=5 &&
              props.limits.maxDescriptorSetStorageImages>=5,"five storage image slots required");
        check(props.limits.maxPerStageDescriptorStorageBuffers>=2 &&
              props.limits.maxDescriptorSetStorageBuffers>=3 &&
              props.limits.maxDescriptorSetStorageBuffersDynamic>=1 &&
              lightBytes%props.limits.minStorageBufferOffsetAlignment==0 &&
              props.limits.maxStorageBufferRange>=lightBytes,"insufficient storage buffer support");
        vkGetPhysicalDeviceMemoryProperties(gpu,&memory);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,nullptr);
        std::vector<VkQueueFamilyProperties> q(n);
        vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,q.data());
        constexpr U req=VK_QUEUE_GRAPHICS_BIT|VK_QUEUE_COMPUTE_BIT;
        while(family<n && (q[family].queueFlags&req)!=req) ++family;
        check(family<n,"graphics+compute queue unavailable");
        VkPhysicalDeviceVulkan13Features f{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES};
        VkPhysicalDeviceFeatures2 caps{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,&f};
        vkGetPhysicalDeviceFeatures2(gpu,&caps);
        check(f.dynamicRendering && f.synchronization2 && f.maintenance4 &&
              caps.features.shaderStorageImageExtendedFormats, "missing rendering or storage feature");
        f={VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES};
        f.dynamicRendering=f.synchronization2=f.maintenance4=VK_TRUE;
        VkPhysicalDeviceFeatures enabled{}; enabled.shaderStorageImageExtendedFormats=VK_TRUE;
        const float priority=1;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex=family; qi.queueCount=1; qi.pQueuePriorities=&priority;
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,&f};
        di.queueCreateInfoCount=1; di.pQueueCreateInfos=&qi; di.pEnabledFeatures=&enabled;
        if(direct) {
            di.enabledExtensionCount=1;
            di.ppEnabledExtensionNames=&hostExt;
        }
        VK(vkCreateDevice(gpu,&di,nullptr,&dev));
        vkGetDeviceQueue(dev,family,0,&queue);
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex=family; pi.flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        VK(vkCreateCommandPool(dev,&pi,nullptr,&pool));
        VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ca.commandPool=pool; ca.commandBufferCount=1; ca.level=VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        VK(vkAllocateCommandBuffers(dev,&ca,&cmd));
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VK(vkCreateFence(dev,&fi,nullptr,&fence));
        stats.open();
        if(stats.file) {
            const U bits=q[family].timestampValidBits;
            check(bits>0 && bits<=64 && props.limits.timestampPeriod>0,"PULSE_STATS requires queue timestamps");
            timestampMask=~uint64_t(0)>>(64-bits);
            VkQueryPoolCreateInfo ci{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
            ci.queryType=VK_QUERY_TYPE_TIMESTAMP;
            ci.queryCount=2;
            VK(vkCreateQueryPool(dev,&ci,nullptr,&timers));
        }

        constexpr auto g=VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        image(rgb,VK_FORMAT_R8G8B8A8_UNORM,g);
        image(nd,VK_FORMAT_R16G16B16A16_SFLOAT,g);
        image(depth,VK_FORMAT_D32_SFLOAT,VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT);
        image(shadow,VK_FORMAT_D32_SFLOAT,VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT|VK_IMAGE_USAGE_SAMPLED_BIT,shadowSize,shadowCount);
        for(U i=0;i<shadowCount;++i) {
            VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
            vi.image=shadow.handle; vi.format=shadow.fmt; vi.viewType=VK_IMAGE_VIEW_TYPE_2D;
            vi.subresourceRange={VK_IMAGE_ASPECT_DEPTH_BIT,0,1,i,1};
            VK(vkCreateImageView(dev,&vi,nullptr,&layers[i].view));
        }
        image(target,VK_FORMAT_R8G8B8A8_UNORM,VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
        buffer(staging,size_t(w)*h*4,VK_BUFFER_USAGE_TRANSFER_DST_BIT,VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
        if(direct)importDisplay(viewBytes);
        bindings();
        // Slot zero holds the active L block. Each B sample has its own immutable
        // copy, so the GPU never races the next sample's inverse or mode write.
        buffer(params,(maxBatch+1)*lightBytes,VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        memset(params.map,0,lightBytes);
        bindStorage(6,params,lightBytes);
        // Keep a valid descriptor for R without reserving a full-sized accumulator.
        allocateFilm(vec4Bytes);
        textureWords(0);
        raster();
        replace(source("shade.spv"));
    }

    VkDeviceMemory alloc(VkMemoryRequirements req, U flags, U preferred=0) {
        U idx=memory.memoryTypeCount;
        for(U want:{flags|preferred,flags}) {
            for(U i=0;i<memory.memoryTypeCount;++i) {
                if((req.memoryTypeBits&(1u<<i)) && (memory.memoryTypes[i].propertyFlags&want)==want) {
                    idx=i; break;
                }
            }
            if(idx<memory.memoryTypeCount) break;
        }
        check(idx<memory.memoryTypeCount,"no compatible Vulkan memory");
        VkMemoryAllocateInfo info{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        info.allocationSize=req.size; info.memoryTypeIndex=idx;
        VkDeviceMemory mem{}; VK(vkAllocateMemory(dev,&info,nullptr,&mem)); return mem;
    }
    void buffer(Buffer& b,size_t bytes,U usage,U preferred,bool deviceOnly=false) {
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size=bytes; bi.usage=usage;
        VK(vkCreateBuffer(dev,&bi,nullptr,&b.handle));
        VkMemoryRequirements req; vkGetBufferMemoryRequirements(dev,b.handle,&req);
        b.mem=alloc(req,deviceOnly ? VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT :
                    (VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT),preferred);
        VK(vkBindBufferMemory(dev,b.handle,b.mem,0));
        if(!deviceOnly)VK(vkMapMemory(dev,b.mem,0,bytes,0,&b.map));
        b.size=bytes;
    }
    void image(Image& im,VkFormat fmt,U usage,VkExtent2D size={},U layerCount=1) {
        if(!size.width)size=extent;
        bool z=fmt==VK_FORMAT_D32_SFLOAT;
        im.fmt=fmt;
        im.range={U(z?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT),0,1,0,layerCount};
        VkFormatProperties fp{}; vkGetPhysicalDeviceFormatProperties(gpu,fmt,&fp);
        U needed=z?VK_FORMAT_FEATURE_DEPTH_STENCIL_ATTACHMENT_BIT:VK_FORMAT_FEATURE_STORAGE_IMAGE_BIT;
        if(usage&VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT) needed|=VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT;
        if(usage&VK_IMAGE_USAGE_TRANSFER_SRC_BIT) needed|=VK_FORMAT_FEATURE_TRANSFER_SRC_BIT;
        if(usage&VK_IMAGE_USAGE_TRANSFER_DST_BIT) needed|=VK_FORMAT_FEATURE_TRANSFER_DST_BIT;
        if(usage&VK_IMAGE_USAGE_SAMPLED_BIT) {
            needed|=VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT;
            VkFormatProperties3 flags{VK_STRUCTURE_TYPE_FORMAT_PROPERTIES_3};
            VkFormatProperties2 props2{VK_STRUCTURE_TYPE_FORMAT_PROPERTIES_2,&flags};
            vkGetPhysicalDeviceFormatProperties2(gpu,fmt,&props2);
            check((flags.optimalTilingFeatures&VK_FORMAT_FEATURE_2_SAMPLED_IMAGE_DEPTH_COMPARISON_BIT)!=0,
                  "D32 shadow comparison unavailable");
        }
        check((fp.optimalTilingFeatures&needed)==needed,"G-buffer format not supported");
        VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ci.imageType=VK_IMAGE_TYPE_2D; ci.format=fmt;
        ci.extent={size.width,size.height,1};
        ci.mipLevels=1; ci.arrayLayers=layerCount; ci.samples=VK_SAMPLE_COUNT_1_BIT;
        ci.tiling=VK_IMAGE_TILING_OPTIMAL; ci.usage=usage;
        VK(vkCreateImage(dev,&ci,nullptr,&im.handle));
        VkMemoryRequirements req; vkGetImageMemoryRequirements(dev,im.handle,&req);
        im.mem=alloc(req,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        VK(vkBindImageMemory(dev,im.handle,im.mem,0));
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image=im.handle; vi.viewType=layerCount==1?VK_IMAGE_VIEW_TYPE_2D:VK_IMAGE_VIEW_TYPE_2D_ARRAY;
        vi.format=fmt; vi.subresourceRange=im.range;
        VK(vkCreateImageView(dev,&vi,nullptr,&im.view));
    }

    void bindings() {
        VkDescriptorSetLayoutBinding b[9]{};
        for(U i=0;i<6;++i) b[i]={i,VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        b[3]={3,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1,VK_SHADER_STAGE_FRAGMENT_BIT,nullptr};
        b[6]={6,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        b[7]={7,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        b[8]={8,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        VkDescriptorSetLayoutCreateInfo si{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        si.bindingCount=9; si.pBindings=b;
        VK(vkCreateDescriptorSetLayout(dev,&si,nullptr,&dsl));
        VkDescriptorPoolSize sizes[]={{VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,5},{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,2},
                                      {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC,1},
                                      {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1}};
        VkDescriptorPoolCreateInfo pi{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pi.maxSets=1; pi.poolSizeCount=4; pi.pPoolSizes=sizes;
        VK(vkCreateDescriptorPool(dev,&pi,nullptr,&descPool));
        VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        ai.descriptorPool=descPool; ai.descriptorSetCount=1; ai.pSetLayouts=&dsl;
        VK(vkAllocateDescriptorSets(dev,&ai,&set));
        bindImage(0,rgb); bindImage(1,nd); bindImage(2,target);
        bindImage(4,rgb); bindImage(5,nd);
        VkSamplerCreateInfo sc{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        sc.minFilter=sc.magFilter=VK_FILTER_LINEAR;
        sc.compareEnable=VK_TRUE; sc.compareOp=VK_COMPARE_OP_LESS_OR_EQUAL;
        sc.addressModeU=sc.addressModeV=sc.addressModeW=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_BORDER;
        sc.borderColor=VK_BORDER_COLOR_FLOAT_OPAQUE_WHITE;
        VK(vkCreateSampler(dev,&sc,nullptr,&shadowSampler));
        VkDescriptorImageInfo view{shadowSampler,shadow.view,shadowReadLayout};
        VkWriteDescriptorSet wr{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        wr.dstSet=set; wr.dstBinding=8; wr.descriptorCount=1;
        wr.descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER; wr.pImageInfo=&view;
        vkUpdateDescriptorSets(dev,1,&wr,0,nullptr);
        VkPushConstantRange range{pushStages,0,sizeof(Push)};
        VkPipelineLayoutCreateInfo li{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        li.pushConstantRangeCount=li.setLayoutCount=1; li.pPushConstantRanges=&range; li.pSetLayouts=&dsl;
        VK(vkCreatePipelineLayout(dev,&li,nullptr,&layout));
    }

    void bindImage(U slot, const Image& img) {
        VkDescriptorImageInfo view{VK_NULL_HANDLE,img.view,VK_IMAGE_LAYOUT_GENERAL};
        VkWriteDescriptorSet wr{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        wr.dstSet=set; wr.dstBinding=slot; wr.descriptorCount=1;
        wr.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_IMAGE; wr.pImageInfo=&view;
        vkUpdateDescriptorSets(dev,1,&wr,0,nullptr);
    }
    VkShaderModule module(const Words& c,U model) {
        check(entry(c,model),"invalid SPIR-V or wrong stage");
        VkShaderModuleCreateInfo i{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        i.codeSize=c.size()*4; i.pCode=c.data();
        VkShaderModule m; VK(vkCreateShaderModule(dev,&i,nullptr,&m)); return m;
    }
    void replace(const Words& c) {
        VkComputePipelineCreateInfo ci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        ci.layout=layout;
        ci.stage={VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,VK_SHADER_STAGE_COMPUTE_BIT,module(c,5),"main"};
        VkPipeline next{};
        auto rc=vkCreateComputePipelines(dev,nullptr,1,&ci,nullptr,&next);
        vkDestroyShaderModule(dev,ci.stage.module,nullptr);
        VK(rc);
        vkDestroyPipeline(dev,shade,nullptr);
        shade=next;
        filmValid=false;
    }
    void raster() {
        VkVertexInputBindingDescription bind{0,40,VK_VERTEX_INPUT_RATE_VERTEX};
        VkVertexInputAttributeDescription attrs[]={{0,0,VK_FORMAT_R32G32B32_SFLOAT,0},
             {1,0,VK_FORMAT_R32G32B32_SFLOAT,12},{2,0,VK_FORMAT_R32G32B32A32_SFLOAT,24}};
        VkPipelineVertexInputStateCreateInfo vi{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        vi.vertexBindingDescriptionCount=1;vi.pVertexBindingDescriptions=&bind;
        vi.vertexAttributeDescriptionCount=3;vi.pVertexAttributeDescriptions=attrs;
        VkPipelineInputAssemblyStateCreateInfo ia{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        ia.topology=VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
        VkViewport viewport{0,0,float(extent.width),float(extent.height),0,1};
        VkRect2D rect{{0,0},extent};
        VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        vp.viewportCount=vp.scissorCount=1; vp.pViewports=&viewport;vp.pScissors=&rect;
        VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        rs.lineWidth=1;
        VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        ms.rasterizationSamples=VK_SAMPLE_COUNT_1_BIT;
        VkPipelineDepthStencilStateCreateInfo ds{VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO};
        ds.depthTestEnable=ds.depthWriteEnable=1;ds.depthCompareOp=VK_COMPARE_OP_LESS;
        VkPipelineColorBlendAttachmentState ca[2]{};
        ca[0].colorWriteMask=ca[1].colorWriteMask=15;
        VkPipelineColorBlendStateCreateInfo cb{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        cb.attachmentCount=2;cb.pAttachments=ca;
        VkFormat formats[]={rgb.fmt,nd.fmt};
        VkPipelineRenderingCreateInfo ri{VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO};
        ri.colorAttachmentCount=2;ri.pColorAttachmentFormats=formats;ri.depthAttachmentFormat=depth.fmt;
        VkPipelineShaderStageCreateInfo stages[]={
            {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,VK_SHADER_STAGE_VERTEX_BIT,module(source("geometry.vert.spv"),0),"main"},
            {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,VK_SHADER_STAGE_FRAGMENT_BIT,module(source("geometry.frag.spv"),4),"main"}};
        VkGraphicsPipelineCreateInfo g{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO,&ri};
        g.layout=layout;g.stageCount=2;g.pStages=stages;
        g.pVertexInputState=&vi;g.pInputAssemblyState=&ia;g.pViewportState=&vp;g.pRasterizationState=&rs;
        g.pMultisampleState=&ms;g.pDepthStencilState=&ds;g.pColorBlendState=&cb;
        auto rc=vkCreateGraphicsPipelines(dev,nullptr,1,&g,nullptr,&geometry);
        for(auto& s:stages)vkDestroyShaderModule(dev,s.module,nullptr);
        VK(rc);

        // Same topology, vertex stride and depth test. The caster pipeline has
        // no colour output or fragment stage. It reads only position and part.
        viewport.width=float(shadowSize.width); viewport.height=float(shadowSize.height);
        rect.extent=shadowSize;
        VkDynamicState scissor=VK_DYNAMIC_STATE_SCISSOR;
        VkPipelineDynamicStateCreateInfo dynamic{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        dynamic.dynamicStateCount=1; dynamic.pDynamicStates=&scissor;
        g.pDynamicState=&dynamic;
        vi.vertexAttributeDescriptionCount=2;
        attrs[1]={2,0,VK_FORMAT_R32_SFLOAT,36};
        ri.colorAttachmentCount=cb.attachmentCount=0;
        ri.pColorAttachmentFormats=nullptr; cb.pAttachments=nullptr;
        g.stageCount=1;
        stages[0].module=module(source("shadow.vert.spv"),0);
        rc=vkCreateGraphicsPipelines(dev,nullptr,1,&g,nullptr,&shadowPipeline);
        vkDestroyShaderModule(dev,stages[0].module,nullptr);
        VK(rc);
    }
    // Vertex/fragment shaders read only the view-projection matrix, geometry
    // and material atlas. Keep their two visibility passes for relighting.
    bool rasterValid=false, hasBlend=false;
    U nextSample=0, rasterSample=0;
    float rasterCamera[16]{};
    static U casterBit(float part) {
        // shadow.vert clamps to 1..255, then excludes parts 24 and higher.
        // Out-of-contract fractional IDs can round either way at a tie.
        if(part<=1.f)return 1u<<1;
        if(part>=24.f)return 0;
        if(!(part>1.f) || part!=float(U(part)))return ~0u;
        return 1u<<U(part);
    }
    void uploadCorners(U first,U n,bool fromMapping,bool replacing) {
        // Bound pipe scratch independently of the mesh size. U reads the
        // shared host mapping directly and retains nothing after its reply.
        constexpr U stride=40, chunk=2048;
        std::array<unsigned char,stride*chunk> scratch;
        if(fromMapping)check(size_t(n)*stride<=staging.size,"patch exceeds shared mapping");
        U changed=0,invalid=0;
        std::array<Bounds,24> boxes{};
        for(U offset=0;offset<n;offset+=chunk) {
            const U length=std::min(chunk,n-offset);
            const size_t bytes=size_t(length)*stride;
            const auto* src=fromMapping?static_cast<const unsigned char*>(output)+size_t(offset)*stride:scratch.data();
            if(!fromMapping)readExact(scratch.data(),bytes);
            auto* old=casters.get()+first+offset;
            for(U i=0;i<length;++i) {
                CasterVertex next;
                memcpy(&next,src+i*stride,3*sizeof(float));
                memcpy(&next.part,src+i*stride+36,sizeof(float));
                if(!replacing) {
                    if(next==old[i])continue;
                    const U bits=casterBit(old[i].part)|casterBit(next.part);
                    changed|=bits;
                    if(old[i].part!=next.part || !(next.part>=1.f && next.part<24.f)
                       || next.part!=float(U(next.part))) {
                        invalid|=bits;
                    } else {
                        // Moving a single corner can change depth along the entire
                        // triangle. Include BOTH unchanged neighbours too, even
                        // when the upload is not aligned or split over packets.
                        auto& b=boxes[U(next.part)];
                        const U base=((first+offset+i)/3)*3;
                        for(U j=0;j<3;++j) {
                            const auto& v=casters[base+j];
                            b.include(v.x,v.y,v.z);
                        }
                        b.include(next.x,next.y,next.z);
                    }
                }
                old[i]=next;
            }
            auto* dst=static_cast<unsigned char*>(vertices.map)+size_t(first+offset)*stride;
            memcpy(dst,src,bytes);
        }
        // Match the last actually drawn mask, including temporarily disabled
        // layers. L can change the pending mask without drawing anything.
        if(changed)for(auto& layer:layers) {
            if(!layer.valid)continue;
            const U affected=U(layer.key.v[16])&changed;
            if(affected&invalid)layer.valid=false;
            else if(affected)for(U p=1;p<24;++p)
                if(affected&(1u<<p))layer.dirty.merge(boxes[p]);
        }
    }
    void mesh(U n) {
        for(auto& layer:layers)layer.valid=false;
        rasterValid=filmValid=false;
        check(n<=24000000 && n%3==0,"invalid triangle stream");
        size_t bytes=size_t(n)*40;
        if(bytes>vertices.size) {
            release(vertices);
            buffer(vertices,bytes,VK_BUFFER_USAGE_VERTEX_BUFFER_BIT,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        }
        if(n!=count) {
            casters.reset();
            if(n)casters=std::make_unique_for_overwrite<CasterVertex[]>(n);
        }
        uploadCorners(0,n,false,true);
        count=n;
        setFringe(0);
    }
    // The previous R has completed its fence, so we can replace any range.
    // Host-coherent memory is made visible to vertex reads by queue submission.
    void patch(U first,U n,bool fromMapping) {
        rasterValid=filmValid=false;
        check(first<=count && n<=count-first,"patch outside active vertex range");
        if(!n)return;
        uploadCorners(first,n,fromMapping,false);
    }
    void setFringe(U n) {
        rasterValid=filmValid=false;
        check(n<=count && n%3==0,"invalid fringe triangle count");
        if((fringe==0)!=(n==0)) {
            if(n && !underRgb.handle) {
                constexpr auto g=VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_STORAGE_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
                image(underRgb,rgb.fmt,g);
                image(underNd,nd.fmt,g);
            }
            // With V 0 the two additional readonly bindings alias the current
            // complete G-buffer. No stale frame and no extra copy in this mode.
            bindImage(4,n?underRgb:rgb);
            bindImage(5,n?underNd:nd);
        }
        fringe=n;
    }
    // Each R waits for its own fence before acknowledging. No command buffer
    // using this descriptor is pending while a T is handled. All draws reset
    // and re-record cmd after any descriptor change. Host writes are coherent.
    void textureWords(U n) {
        rasterValid=filmValid=false;
        constexpr U maxWords=120u*1024*1024/sizeof(U);
        check(n<=maxWords,"texture payload exceeds 120 MiB");
        const size_t bytes=sizeof(U)*size_t(std::max(1u,n));
        check(bytes<=props.limits.maxStorageBufferRange,"texture payload exceeds Vulkan storage range");
        if(textures.size<bytes) {
            release(textures);
            buffer(textures,bytes,VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        }
        hasBlend=false;
        if(n) {
            // Validate metadata in system RAM; do not read mapped GPU memory.
            const U total=readU();
            check(total<=(n-1)/4,"truncated cel atlas");
            const U headerWords=1+4*total;
            Words table(headerWords);
            table[0]=total;
            readExact(table.data()+1,(headerWords-1)*sizeof(U));
            for(U i=0;i<total;++i) {
                const U base=table[1+3*i], w=table[2+3*i], h=table[3+3*i];
                const U flags=table[1+3*total+i];
                check(w && h && base>=headerWords && base<=n && uint64_t(w)*h<=n-base,
                      "invalid cel texture extent");
                check(flags<7 && (flags&3u)!=3u,"invalid cel material flags");
                hasBlend|=(flags&3u)==2u;
            }
            memcpy(textures.map,table.data(),headerWords*sizeof(U));
            readExact(static_cast<U*>(textures.map)+headerWords,(n-headerWords)*sizeof(U));
        }
        else memset(textures.map,0,sizeof(U));
        // Clamp to this upload, never expose stale tail words via words.length().
        bindStorage(3,textures,bytes);
    }
    void bindStorage(U slot,const Buffer& b,size_t bytes) {
        VkDescriptorBufferInfo span{b.handle,0,bytes};
        VkWriteDescriptorSet wr{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        wr.dstSet=set; wr.dstBinding=slot; wr.descriptorCount=1;
        wr.descriptorType=slot==6?VK_DESCRIPTOR_TYPE_STORAGE_BUFFER_DYNAMIC:VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        wr.pBufferInfo=&span;
        vkUpdateDescriptorSets(dev,1,&wr,0,nullptr);
    }
    void allocateFilm(size_t bytes) {
        check(bytes<=props.limits.maxStorageBufferRange,"film exceeds Vulkan storage range");
        release(film);
        buffer(film,bytes,VK_BUFFER_USAGE_STORAGE_BUFFER_BIT|VK_BUFFER_USAGE_TRANSFER_SRC_BIT,0,true);
        bindStorage(7,film,bytes);
        filmValid=false;
    }
    void transition(Image& i,VkImageLayout old,VkImageLayout next,
                    uint64_t srcStage,uint64_t srcAccess,uint64_t dstStage,uint64_t dstAccess) {
        VkImageMemoryBarrier2 b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2};
        b.srcStageMask=srcStage;b.srcAccessMask=srcAccess;
        b.dstStageMask=dstStage;b.dstAccessMask=dstAccess;
        b.oldLayout=old;b.newLayout=next;
        b.srcQueueFamilyIndex=b.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED;
        b.image=i.handle;b.subresourceRange=i.range;
        VkDependencyInfo d{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};d.imageMemoryBarrierCount=1;d.pImageMemoryBarriers=&b;
        vkCmdPipelineBarrier2(cmd,&d);
    }
    void begin() {
        VK(vkResetCommandBuffer(cmd,0));
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VK(vkBeginCommandBuffer(cmd,&bi));
    }
    void publishWrites(bool accumulating) {
        VkMemoryBarrier2 barrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER_2};
        if(accumulating) {
            // Same queue: the next A consumes this sum in compute, or a D copies
            // part of it. A fence alone is not our shader-to-shader memory barrier.
            barrier.srcStageMask=VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
            barrier.srcAccessMask=VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT;
            barrier.dstStageMask=VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT|VK_PIPELINE_STAGE_2_COPY_BIT;
            barrier.dstAccessMask=VK_ACCESS_2_SHADER_STORAGE_READ_BIT|VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT|
                                  VK_ACCESS_2_TRANSFER_READ_BIT;
        } else {
            barrier.srcStageMask=VK_PIPELINE_STAGE_2_COPY_BIT;
            barrier.srcAccessMask=VK_ACCESS_2_TRANSFER_WRITE_BIT;
            barrier.dstStageMask=VK_PIPELINE_STAGE_2_HOST_BIT;
            barrier.dstAccessMask=VK_ACCESS_2_HOST_READ_BIT;
        }
        VkDependencyInfo dep{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        dep.memoryBarrierCount=1;dep.pMemoryBarriers=&barrier;
        vkCmdPipelineBarrier2(cmd,&dep);
    }
    void finish(bool accumulating,Sample* sample=nullptr) {
        publishWrites(accumulating);
        if(sample)vkCmdWriteTimestamp2(cmd,VK_PIPELINE_STAGE_2_BOTTOM_OF_PIPE_BIT,timers,1);
        VK(vkEndCommandBuffer(cmd));
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};si.commandBufferCount=1;si.pCommandBuffers=&cmd;
        VK(vkResetFences(dev,1,&fence));
        if(sample)sample->recorded=Clock::now();
        VK(vkQueueSubmit(queue,1,&si,fence));
        if(sample)sample->submitted=Clock::now();
        VK(vkWaitForFences(dev,1,&fence,VK_TRUE,30000000000ULL));
        if(sample)sample->waited=Clock::now();
    }
    size_t pixels() const { return size_t(extent.width)*extent.height; }
    void download(U plane,U first,U n) {
        check(filmValid,"film uninitialized");
        check(plane<planes && first<pixels() && n && n<=pixels()-first,"outside film plane");
        const size_t bytes=size_t(n)*vec4Bytes;
        check(bytes<=staging.size,"download exceeds shared mapping");
        VkBufferCopy range{(pixels()*plane+first)*vec4Bytes,0,bytes};
        begin();
        vkCmdCopyBuffer(cmd,film.handle,staging.handle,1,&range);
        finish(false);
        memcpy(output,staging.map,bytes);
    }
    bool restrictShadow(const Bounds& box,const Push& key,VkRect2D& rect) {
        // An affine clip coordinate divided by positive w has its extrema
        // on corners of the box. Reject near-plane crossings and ill-conditioned
        // f32 transforms rather than risk an underestimated footprint.
        double lo[2]={1.,1.},hi[2]={-1.,-1.};
        for(U i=0;i<8;++i) {
            double q[4]{},scale=0.;
            for(U c=0;c<4;++c) {
                const double value=c==3?1.:((i&(1u<<c))?box.hi[c]:box.lo[c]);
                for(U r=0;r<4;++r) {
                    const double term=value*key.v[4*c+r];
                    q[r]+=term;
                    scale=std::max(scale,std::abs(term));
                }
            }
            if(!(q[3]>1.e-6 && q[2]>scale*2.e-6 && scale<=q[3]*256.))return false;
            for(U r=0;r<2;++r) {
                const double t=q[r]/q[3];
                lo[r]=std::min(lo[r],t);
                hi[r]=std::max(hi[r],t);
            }
        }
        int first[2]{},last[2]{};
        for(U r=0;r<2;++r) {
            const int dim=int(r?shadowSize.height:shadowSize.width);
            if(hi[r]<-1. || lo[r]>1.)return false;
            first[r]=std::max(0,int(std::floor((lo[r]+1.)*.5*dim))-3);
            last[r]=std::min(dim,int(std::ceil((hi[r]+1.)*.5*dim))+3);
        }
        const U w=U(last[0]-first[0]), h=U(last[1]-first[1]);
        if(!w || !h || w*h>shadowSize.width*shadowSize.height/2)return false;
        rect={{first[0],first[1]},{w,h}};
        return true;
    }
    void updateShadow(U index) {
        // The light matrix and caster mask alone determine which opaque
        // triangles enter this depth image. Camera jitter never enters the key.
        const auto* v=lightInput.data();
        auto& layer=layers[index];
        const U matrix=index?64+6*(index-1):56;
        const float mask=v[(index?matrix+4:7)*4];
        check(mask>=0.f && mask<=16777215.f && std::floor(mask)==mask,"invalid shadow caster mask");
        if(mask==0 && layer.initialized)return;
        Push key{};
        VkRect2D area{{0,0},shadowSize};
        bool partial=false;
        if(mask>0) {
            memcpy(key.v,v+matrix*4,16*sizeof(float));
            key.v[16]=mask;
            if(layer.valid && memcmp(&key,&layer.key,sizeof(key))==0) {
                if(!layer.dirty.set)return;
                partial=restrictShadow(layer.dirty,key,area);
            }
            for(float f:key.v)check(std::isfinite(f),"invalid shadow projection");
        }
        constexpr auto cs=VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
        constexpr auto sr=VK_ACCESS_2_SHADER_SAMPLED_READ_BIT;
        constexpr auto ds=VK_PIPELINE_STAGE_2_EARLY_FRAGMENT_TESTS_BIT|VK_PIPELINE_STAGE_2_LATE_FRAGMENT_TESTS_BIT;
        constexpr auto dw=VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
        constexpr auto dl=VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
        Image slice=shadow;
        slice.range.baseArrayLayer=index;
        slice.range.layerCount=1;
        transition(slice,layer.initialized?shadowReadLayout:VK_IMAGE_LAYOUT_UNDEFINED,dl,
                   layer.initialized?(cs|ds):0,layer.initialized?(sr|dw):0,ds,dw|VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_READ_BIT);
        // Clear once on the first disabled draw, so binding 8 is always a
        // well-defined, readable depth image even during shader hot reload.
        VkRenderingAttachmentInfo a{VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO};
        a.imageView=layer.view; a.imageLayout=dl;
        a.loadOp=VK_ATTACHMENT_LOAD_OP_CLEAR; a.storeOp=VK_ATTACHMENT_STORE_OP_STORE;
        a.clearValue.depthStencil.depth=1.f;
        VkRenderingInfo ri{VK_STRUCTURE_TYPE_RENDERING_INFO};
        // Load-op clear is confined to the render area. Retain the full viewport
        // and redraw all potential occluders intersecting the exact same scissor.
        ri.renderArea=area; ri.layerCount=1; ri.pDepthAttachment=&a;
        vkCmdBeginRendering(cmd,&ri);
        if(mask>0 && count) {
            VkDeviceSize offset=0;
            vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,shadowPipeline);
            vkCmdSetScissor(cmd,0,1,&area);
            vkCmdPushConstants(cmd,layout,pushStages,0,sizeof(key),&key);
            vkCmdBindVertexBuffers(cmd,0,1,&vertices.handle,&offset);
            vkCmdDraw(cmd,count,1,0,0);
            ++layer.draws;
            if(partial){++regionDraws; regionPixels+=uint64_t(area.extent.width)*area.extent.height;}
        }
        vkCmdEndRendering(cmd);
        transition(slice,dl,shadowReadLayout,ds,dw,cs,sr);
        layer.initialized=true;
        layer.valid=mask>0;
        layer.key=key;
        layer.dirty={};
    }
    double draw(const Push& first,U mode,U id,const std::vector<BatchItem>* batch=nullptr) {
        auto t=Clock::now();
        const bool accumulating=(mode==1 || mode==2);
        // A negative art.w writes only the depth preview to target, bypassing
        // all film planes. Never acknowledge that as a successful accumulation.
        auto validatePush=[accumulating](const Push& pc) {
            for(float v:pc.v)if(!std::isfinite(v))throw std::runtime_error("nonfinite push constant");
            if(accumulating)check(pc.v[27]>=0.f,"depth preview cannot accumulate");
        };
        if(batch) {
            check(lightBound,"batch requires a light block");
            check(accumulating && !batch->empty() && batch->size()<=maxBatch,"invalid batch");
            for(const auto& item:*batch) {
                validatePush(item.push);
                for(float v:item.inverse)if(!std::isfinite(v))throw std::runtime_error("nonfinite inverse");
            }
        } else validatePush(first);
        Sample current;
        Sample* sample=nullptr;
        if(timers) {
            if(stats.rows.size()==stats.rows.capacity()&&!stats.flush())throw std::runtime_error("Pulse stats flush failed");
            sample=&current;
            sample->start=t;
            sample->sequence=id;
            sample->op=batch?'B':accumulating?'A':mode==3?'Z':'R';
            sample->bytes=accumulating?0:staging.size;
            sample->direct=!accumulating && imported.handle!=VK_NULL_HANDLE;
        }
        if(mode==3)check(filmValid,"resolve without a film");
        if(accumulating) {
            const size_t bytes=pixels()*planes*vec4Bytes;
            if(film.size!=bytes)allocateFilm(bytes);
            check(mode==1 || filmValid,"accumulation without first sample");
        }
        if(batch) {
            auto block=lightInput;
            for(size_t i=0;i<batch->size();++i) {
                const auto& item=(*batch)[i];
                memcpy(block.data()+4,item.inverse,sizeof(item.inverse));
                block[63*4]=i?2.f:float(mode);
                memcpy(static_cast<char*>(params.map)+(i+1)*lightBytes,block.data(),lightBytes);
            }
        } else {
            static_cast<float*>(params.map)[63*4]=float(mode);
        }
        begin();
        if(sample) {
            vkCmdResetQueryPool(cmd,timers,0,2);
            vkCmdWriteTimestamp2(cmd,VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT,timers,0);
        }
        if(mode!=3)for(U i=0;i<shadowCount;++i)updateShadow(i);
        bool raster=false;
        // A and B share one sequence. R and Z do not advance the current film.
        U phase=mode==2 ? nextSample : 0;
        if(batch) {
            for(U i=0;i<batch->size();++i) {
                if(i)publishWrites(true);
                raster|=record((*batch)[i].push,true,(i+1)*lightBytes,i!=0,phase);
                phase=(phase+1)&31u;
            }
        } else {
            raster=record(first,accumulating,0,false,phase);
            phase=(phase+1)&31u;
        }
        finish(accumulating,sample);
        if(accumulating){filmValid=true;nextSample=phase;}
        else if(!imported.handle)memcpy(display?static_cast<unsigned char*>(display)+header:output,staging.map,staging.size);
        if(sample) {
            sample->copied=Clock::now();
            sample->raster=raster;
            uint64_t ticks[2]{};
            VK(vkGetQueryPoolResults(dev,timers,0,2,sizeof(ticks),ticks,sizeof(uint64_t),VK_QUERY_RESULT_64_BIT));
            sample->gpu=double((ticks[1]-ticks[0])&timestampMask)*double(props.limits.timestampPeriod)*1.e-6;
            sample->done=Clock::now();
            stats.rows.push_back(*sample);
            return ms(t,sample->done);
        }
        return ms(t,Clock::now());
    }
    bool record(const Push& p,bool accumulating,U paramOffset,bool another,U phase) {
        constexpr auto co=VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT;
        constexpr auto cw=VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT;
        constexpr auto cs=VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
        constexpr auto cl=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        constexpr auto dl=VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
        constexpr auto gen=VK_IMAGE_LAYOUT_GENERAL;
        constexpr auto ds=VK_PIPELINE_STAGE_2_EARLY_FRAGMENT_TESTS_BIT|VK_PIPELINE_STAGE_2_LATE_FRAGMENT_TESTS_BIT;
        constexpr auto da=VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_READ_BIT|VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
        // A second sample in the same submission cannot use the old fence to
        // order attachment reuse. Even discarding contents via UNDEFINED needs
        // a dependency on all previous reads/writes of the reused image.
        auto discard=[&](Image& image,VkImageLayout next,uint64_t stage,uint64_t access) {
            transition(image,VK_IMAGE_LAYOUT_UNDEFINED,next,
                       another?VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT:0,
                       another?VK_ACCESS_2_MEMORY_WRITE_BIT:0,stage,access);
        };
        vkCmdPushConstants(cmd,layout,pushStages,0,sizeof(p),&p);
        const bool needRaster=!rasterValid || (hasBlend && phase!=rasterSample) ||
                               memcmp(rasterCamera,p.v,sizeof(rasterCamera))!=0;
        if (needRaster) {
        Image& baseColor=fringe?underRgb:rgb;
        Image& baseNormal=fringe?underNd:nd;
        for(auto i:{&baseColor,&baseNormal})discard(*i,cl,co,cw);
        discard(depth,dl,ds,da);
        VkRenderingAttachmentInfo attachments[3]{};
        VkImageView views[]={baseColor.view,baseNormal.view,depth.view};
        for(int i=0;i<3;++i) {
            auto& a=attachments[i];a.sType=VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO;
            a.imageView=views[i];a.imageLayout=i==2?dl:cl;a.loadOp=VK_ATTACHMENT_LOAD_OP_CLEAR;
            a.storeOp=(i==2 && !fringe)?VK_ATTACHMENT_STORE_OP_DONT_CARE:VK_ATTACHMENT_STORE_OP_STORE;
        }
        attachments[2].clearValue.depthStencil.depth=1;
        VkRenderingInfo ri{VK_STRUCTURE_TYPE_RENDERING_INFO};
        ri.renderArea.extent=extent;ri.layerCount=1;ri.colorAttachmentCount=2;
        ri.pColorAttachments=attachments;ri.pDepthAttachment=&attachments[2];
        vkCmdBeginRendering(cmd,&ri);
        if(count) {
            VkDeviceSize offset=0;
            vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,geometry);
            vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,layout,0,1,&set,1,&paramOffset);
            vkCmdBindVertexBuffers(cmd,0,1,&vertices.handle,&offset);
            if(count>fringe)vkCmdDraw(cmd,count-fringe,1,0,phase);
        }
        vkCmdEndRendering(cmd);
        if(fringe) {
            constexpr auto copyStage=VK_PIPELINE_STAGE_2_COPY_BIT;
            constexpr auto read=VK_ACCESS_2_TRANSFER_READ_BIT;
            constexpr auto write=VK_ACCESS_2_TRANSFER_WRITE_BIT;
            constexpr auto src=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
            constexpr auto dst=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
            VkImageCopy region{};
            region.srcSubresource=region.dstSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
            region.extent={extent.width,extent.height,1};
            auto preserve=[&](Image& base,Image& full) {
                transition(base,cl,src,co,cw,copyStage,read);
                discard(full,dst,copyStage,write);
                vkCmdCopyImage(cmd,base.handle,src,full.handle,dst,1,&region);
                transition(base,src,gen,copyStage,read,cs,VK_ACCESS_2_SHADER_STORAGE_READ_BIT);
                transition(full,dst,cl,copyStage,write,co,VK_ACCESS_2_COLOR_ATTACHMENT_READ_BIT|cw);
            };
            preserve(underRgb,rgb);
            preserve(underNd,nd);
            // Preserve the base depth test across rendering instances. Foreground
            // occluders still win when the fringe is behind them.
            transition(depth,dl,dl,ds,da,ds,da);
            attachments[0].imageView=rgb.view;
            attachments[1].imageView=nd.view;
            attachments[2].storeOp=VK_ATTACHMENT_STORE_OP_DONT_CARE;
            for(auto& a:attachments)a.loadOp=VK_ATTACHMENT_LOAD_OP_LOAD;
            vkCmdBeginRendering(cmd,&ri);
            vkCmdDraw(cmd,fringe,1,count-fringe,phase);
            vkCmdEndRendering(cmd);
        }
        for(auto i:{&rgb,&nd})transition(*i,cl,gen,co,cw,cs,VK_ACCESS_2_SHADER_STORAGE_READ_BIT);
        }
        discard(target,gen,cs,VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,shade);
        vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,layout,0,1,&set,1,&paramOffset);
        vkCmdDispatch(cmd,(extent.width+7)/8,(extent.height+7)/8,1);
        if(!accumulating) {
            transition(target,gen,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,cs,VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                       VK_PIPELINE_STAGE_2_COPY_BIT,VK_ACCESS_2_TRANSFER_READ_BIT);
            VkBufferImageCopy copy{}; copy.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
            copy.imageExtent={extent.width,extent.height,1};
            // Only R/Z target the public buffer. The existing transfer-to-host
            // barrier and fence still precede the reply and host publication.
            copy.bufferOffset=imported.handle?header:0;
            vkCmdCopyImageToBuffer(cmd,target.handle,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                                   imported.handle?imported.handle:staging.handle,1,&copy);
        }
        if (needRaster) {
            memcpy(rasterCamera,p.v,sizeof(rasterCamera));
            rasterSample=phase;
            rasterValid=true;
        }
        return needRaster;
    }
};

int main(int argc,char** argv) try {
    check(argc>=4 && argc<=6,"atelier.exe WIDTH HEIGHT MAPPING [DISPLAY|- [SHADOW_SIZE]]");
    _setmode(_fileno(stdin),_O_BINARY); _setmode(_fileno(stdout),_O_BINARY);
    const char* channelName=argc>=5 && strcmp(argv[4],"-")?argv[4]:nullptr;
    const bool direct=channelName && requestDirect();
    loadVulkan(direct);
    Core g;
    if(argc==6){
        U n=dimension(argv[5]);
        check(n==2048 || n==4096,"use 2048 or 4096 shadow texels");
        g.shadowSize={n,n};
    }
    g.start(dimension(argv[1]),dimension(argv[2]),argv[3],channelName,direct);
    printf("READY %s\n",g.props.deviceName);fflush(stdout);
    for(;;) {
        int op=getchar();
        if(op=='Q'||op==EOF)break;
        if(op=='M') {
            g.mesh(readU());printf("M %u\n",g.count);
        } else if(op=='P'||op=='U') {
            U first=readU(); U n=readU();
            g.patch(first,n,op=='U');printf("%c %u %u\n",op,first,n);
        } else if(op=='V') {
            U n=readU();g.setFringe(n);printf("V %u\n",n);
        } else if(op=='T') {
            U n=readU();g.textureWords(n);printf("T %u\n",n);
        } else if(op=='L') {
            g.readLights();puts("L OK");
        } else if(op=='J') {
            printf("J %llu %llu\n",static_cast<unsigned long long>(g.regionDraws),
                static_cast<unsigned long long>(g.regionPixels));
        } else if(op=='C') {
            printf("C");
            for(const auto& layer:g.layers)printf(" %llu",static_cast<unsigned long long>(layer.draws));
            putchar('\n');
        } else if(op=='A') {
            U id=readU(); U mode=readU();
            check(mode==1 || mode==2,"invalid accumulation mode");
            Push p;readExact(&p,sizeof(p));
            printf("A %u %.6f\n",id,g.draw(p,mode,id));
        } else if(op=='B') {
            U id=readU(); U mode=readU(); U n=readU();
            check(n && n<=maxBatch && (mode==1 || mode==2),"invalid batch dimensions");
            std::vector<BatchItem> items(n);
            readExact(items.data(),items.size()*sizeof(BatchItem));
            printf("B %u %.6f\n",id,g.draw(items.front().push,mode,id,&items));
        } else if(op=='D') {
            U plane=readU(); U first=readU(); U n=readU();
            g.download(plane,first,n);printf("D %u %u %u\n",plane,first,n);
        } else if(op=='R') {
            auto id=readU();Push p;readExact(&p,sizeof(p));
            printf("R %u %.6f\n",id,g.draw(p,0,id));
        } else if(op=='Z') {
            auto id=readU();Push p;readExact(&p,sizeof(p));
            printf("Z %u %.6f\n",id,g.draw(p,3,id));
        } else if(op=='S') {
            U bytes=readU();check(bytes<=shaderLimit,"oversized shader");
            Words words((bytes+3)/4);readExact(words.data(),bytes);
            try {
                check(bytes%4==0,"unaligned shader");g.replace(words);puts("S OK");
            } catch(const std::exception& e) {
                fprintf(stderr,"shader: %s\n",e.what());puts("S FAIL");
            }
        } else throw std::runtime_error("unknown opcode");
        if(fflush(stdout)!=0)break;
    }
    check(g.stats.flush(),"Pulse stats flush failed");
    return 0;
} catch(const std::exception& e) {
    fprintf(stderr,"atelier: %s\n",e.what());return 1;
}
