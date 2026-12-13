// SPDX-License-Identifier: MIT
// Unprivileged CPU-only NDK/Vulkan AHardwareBuffer smoke test.
// Uses a fresh unprotected offscreen RGBA image. No external files or hardware
// handles are read by this program. There is no AHB lock, direct map or export.
#define VK_USE_PLATFORM_ANDROID_KHR 1
#define VK_NO_PROTOTYPES 1
#include <android/hardware_buffer.h>
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define IPROCS(X) X(DestroyInstance) X(EnumeratePhysicalDevices) X(GetPhysicalDeviceProperties) \
 X(GetPhysicalDeviceQueueFamilyProperties) X(GetPhysicalDeviceMemoryProperties) X(EnumerateDeviceExtensionProperties) \
 X(GetPhysicalDeviceFeatures2) X(GetPhysicalDeviceImageFormatProperties2) X(CreateDevice) X(GetDeviceProcAddr)
#define DPROCS(X) X(DestroyDevice) X(GetDeviceQueue) X(GetAndroidHardwareBufferPropertiesANDROID) \
 X(CreateImage) X(DestroyImage) X(AllocateMemory) X(FreeMemory) X(BindImageMemory) X(GetImageSubresourceLayout) \
 X(CreateBuffer) X(GetBufferMemoryRequirements) X(BindBufferMemory) X(DestroyBuffer) X(MapMemory) X(UnmapMemory) \
 X(CreateCommandPool) X(DestroyCommandPool) X(AllocateCommandBuffers) X(BeginCommandBuffer) X(EndCommandBuffer) \
 X(CmdPipelineBarrier) X(CmdClearColorImage) X(CmdCopyImageToBuffer) X(CreateFence) X(DestroyFence) X(QueueSubmit) X(WaitForFences)
#define DECLARE(n) static PFN_vk##n vk##n;
IPROCS(DECLARE)
DPROCS(DECLARE)
DECLARE(GetImageSubresourceLayout2EXT)

enum { W=16,H=16,ROW=W*4,BYTES=ROW*H,GUARD=256,CAP=BYTES+2*GUARD,MAX_ALLOC=16*1024*1024 };
static int has(const VkExtensionProperties *extensions,uint32_t count,const char *name){
    for(uint32_t i=0;i<count;i++)if(!strcmp(extensions[i].extensionName,name)&&extensions[i].specVersion>=1)return 1;
    return 0;
}
static uint32_t memtype(const VkPhysicalDeviceMemoryProperties *mp,uint32_t mask,VkMemoryPropertyFlags need){
    const VkMemoryPropertyFlags avoid=VK_MEMORY_PROPERTY_PROTECTED_BIT|VK_MEMORY_PROPERTY_LAZILY_ALLOCATED_BIT;
    for(uint32_t i=0;i<mp->memoryTypeCount && i<32;i++){
        VkMemoryPropertyFlags f=mp->memoryTypes[i].propertyFlags;
        if((mask&(1u<<i)) && !(f&avoid) && (f&need)==need)return i;
    }
    return UINT32_MAX;
}
#define FAIL(s) do { reason=(s); result=1; goto done; } while(0)
#define UNSUPPORTED(s) do { reason=(s); result=77; goto done; } while(0)
#define CHECK(x,s) do { if(!(x)) FAIL(s); } while(0)
#define VK(x,s) do { vr=(x); if(vr!=VK_SUCCESS) FAIL(s); } while(0)
#define CREATE(x,out,s) do { vr=(x); if(vr!=VK_SUCCESS){ out=0; FAIL(s); } } while(0)
#define LOAD_I(n) vk##n=(PFN_vk##n)get(instance,"vk"#n); CHECK(vk##n,"missing_vk"#n);
#define LOAD_D(n) vk##n=(PFN_vk##n)vkGetDeviceProcAddr(device,"vk"#n); CHECK(vk##n,"missing_vk"#n);

int main(int argc,char **argv){
    (void)argv;
    if(argc!=1) return 64;
    alarm(60);
    const char *mode="framework-loader";
    const char *reason;
    int result=1,compression=0,bound=0,layout_ok=0,fenced=0,pending=0,allocation_ok=0;
    unsigned pixels=0;
    VkResult vr=VK_SUCCESS;
    VkInstance instance=VK_NULL_HANDLE;
    VkPhysicalDevice physical=VK_NULL_HANDLE;
    VkDevice device=VK_NULL_HANDLE;
    VkQueue queue=VK_NULL_HANDLE;
    VkCommandPool pool=VK_NULL_HANDLE;
    VkFence fence=VK_NULL_HANDLE;
    VkImage image=VK_NULL_HANDLE;
    VkBuffer stage=VK_NULL_HANDLE;
    VkDeviceMemory imem=VK_NULL_HANDLE,bmem=VK_NULL_HANDLE;
    VkExtensionProperties *extensions=NULL;
    AHardwareBuffer *ahb=NULL;
    void *mapped=NULL;
    void *lib=dlopen("libvulkan.so",RTLD_NOW|RTLD_LOCAL);
    CHECK(lib,"open_library");
    PFN_vkGetInstanceProcAddr get=(PFN_vkGetInstanceProcAddr)dlsym(lib,"vkGetInstanceProcAddr");
    CHECK(get,"instance_proc_addr");
    PFN_vkCreateInstance create=(PFN_vkCreateInstance)get(NULL,"vkCreateInstance");
    CHECK(create,"create_instance_proc");
    VkApplicationInfo app={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.pApplicationName="AHB offscreen test",.apiVersion=VK_API_VERSION_1_1};
    VkInstanceCreateInfo ii={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&app};
    vr=create(&ii,NULL,&instance);
    if(vr!=VK_SUCCESS)instance=VK_NULL_HANDLE;
    if(vr==VK_ERROR_INCOMPATIBLE_DRIVER)UNSUPPORTED("vulkan_1_1");
    CHECK(vr==VK_SUCCESS,"instance");
    IPROCS(LOAD_I)
    uint32_t n=0;
    VK(vkEnumeratePhysicalDevices(instance,&n,NULL),"physical_count");
    if(!n)UNSUPPORTED("no_vulkan_device");
    CHECK(n<=16,"physical_count_out_of_range");
    VkPhysicalDevice list[16];
    VK(vkEnumeratePhysicalDevices(instance,&n,list),"physical_devices");
    for(uint32_t i=0;i<n;++i){
        VkPhysicalDeviceProperties pd={0};
        vkGetPhysicalDeviceProperties(list[i],&pd);
        if(pd.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU && pd.apiVersion>=VK_API_VERSION_1_1){physical=list[i];break;}
    }
    if(!physical)UNSUPPORTED("cpu_vulkan_1_1");
    n=0;
    VK(vkEnumerateDeviceExtensionProperties(physical,NULL,&n,NULL),"extension_count");
    if(!n)UNSUPPORTED("no_ahb_extension");
    CHECK(n<2048,"extension_count_out_of_range");
    extensions=calloc(n,sizeof(*extensions));CHECK(extensions,"alloc_extensions");
    VK(vkEnumerateDeviceExtensionProperties(physical,NULL,&n,extensions),"extensions");
    const char *names[]={VK_ANDROID_EXTERNAL_MEMORY_ANDROID_HARDWARE_BUFFER_EXTENSION_NAME,
                         VK_EXT_QUEUE_FAMILY_FOREIGN_EXTENSION_NAME,VK_EXT_IMAGE_COMPRESSION_CONTROL_EXTENSION_NAME};
    if(!has(extensions,n,names[0]))UNSUPPORTED("no_ahb_extension");
    if(!has(extensions,n,names[1]))UNSUPPORTED("no_foreign_queue_extension");
    VkPhysicalDeviceImageCompressionControlFeaturesEXT features={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_COMPRESSION_CONTROL_FEATURES_EXT};
    if(has(extensions,n,names[2])){
        VkPhysicalDeviceFeatures2 available={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&features};
        vkGetPhysicalDeviceFeatures2(physical,&available);
        compression=features.imageCompressionControl==VK_TRUE;
    }
    const VkExternalMemoryHandleTypeFlagBits type=VK_EXTERNAL_MEMORY_HANDLE_TYPE_ANDROID_HARDWARE_BUFFER_BIT_ANDROID;
    VkImageCompressionControlEXT control={.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_CONTROL_EXT,.flags=VK_IMAGE_COMPRESSION_DISABLED_EXT};
    VkPhysicalDeviceExternalImageFormatInfo ei={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_IMAGE_FORMAT_INFO,
        .pNext=compression?&control:NULL,.handleType=type};
    VkPhysicalDeviceImageFormatInfo2 qi={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,.pNext=&ei,
        .format=VK_FORMAT_R8G8B8A8_UNORM,.type=VK_IMAGE_TYPE_2D,.tiling=VK_IMAGE_TILING_LINEAR,
        .usage=VK_IMAGE_USAGE_TRANSFER_SRC_BIT|VK_IMAGE_USAGE_TRANSFER_DST_BIT|VK_IMAGE_USAGE_SAMPLED_BIT};
    VkAndroidHardwareBufferUsageANDROID usage={.sType=VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_USAGE_ANDROID};
    VkExternalImageFormatProperties ep={.sType=VK_STRUCTURE_TYPE_EXTERNAL_IMAGE_FORMAT_PROPERTIES,.pNext=&usage};
    VkImageFormatProperties2 info={.sType=VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2,.pNext=&ep};
    vr=vkGetPhysicalDeviceImageFormatProperties2(physical,&qi,&info);
    if(vr==VK_ERROR_FORMAT_NOT_SUPPORTED)UNSUPPORTED("linear_rgba_ahb");
    CHECK(vr==VK_SUCCESS,"query_image_format");
    const VkExternalMemoryProperties ex=ep.externalMemoryProperties;
    if(!(ex.externalMemoryFeatures&VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT) || !(ex.compatibleHandleTypes&type))
        UNSUPPORTED("not_importable");
    if(info.imageFormatProperties.maxExtent.width<W || info.imageFormatProperties.maxExtent.height<H ||
       !info.imageFormatProperties.maxMipLevels || !info.imageFormatProperties.maxArrayLayers ||
       !(info.imageFormatProperties.sampleCounts&VK_SAMPLE_COUNT_1_BIT))UNSUPPORTED("image_constraints");
    const uint64_t ahb_usage=usage.androidHardwareBufferUsage;
    if(!(ahb_usage&AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE) ||
       (ahb_usage&(AHARDWAREBUFFER_USAGE_PROTECTED_CONTENT|AHARDWAREBUFFER_USAGE_GPU_MIPMAP_COMPLETE|AHARDWAREBUFFER_USAGE_GPU_CUBE_MAP)))
        UNSUPPORTED("incompatible_buffer_usage");
    AHardwareBuffer_Desc desc={.width=W,.height=H,.layers=1,.format=AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM,.usage=ahb_usage};
    if(!AHardwareBuffer_isSupported(&desc))UNSUPPORTED("allocator_format");
    n=0;vkGetPhysicalDeviceQueueFamilyProperties(physical,&n,NULL);
    if(!n)UNSUPPORTED("no_queues");
    CHECK(n<=128,"queue_count");
    VkQueueFamilyProperties qp[128];
    vkGetPhysicalDeviceQueueFamilyProperties(physical,&n,qp);
    uint32_t q=0;
    for(;q<n;q++)if(qp[q].queueCount && (qp[q].queueFlags&VK_QUEUE_GRAPHICS_BIT))break;
    if(q==n)UNSUPPORTED("no_graphics_queue");
    const float priority=1.0f;
    VkDeviceQueueCreateInfo queue_ci={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueFamilyIndex=q,.queueCount=1,.pQueuePriorities=&priority};
    VkDeviceCreateInfo dc={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.pNext=compression?&features:NULL,
       .queueCreateInfoCount=1,.pQueueCreateInfos=&queue_ci,.enabledExtensionCount=compression?3u:2u,.ppEnabledExtensionNames=names};
    CREATE(vkCreateDevice(physical,&dc,NULL,&device),device,"device");
    DPROCS(LOAD_D)
    if(compression){LOAD_D(GetImageSubresourceLayout2EXT)}
    vkGetDeviceQueue(device,q,0,&queue);CHECK(queue,"queue");
    int ahb_result=AHardwareBuffer_allocate(&desc,&ahb);
    if(ahb_result!=0)ahb=NULL;
    CHECK(ahb,"ahb_allocate");
    AHardwareBuffer_Desc actual={0};
    AHardwareBuffer_describe(ahb,&actual);
    CHECK(actual.width==W && actual.height==H && actual.layers==1 && actual.format==desc.format && actual.stride>=W &&
          (actual.usage&ahb_usage)==ahb_usage && !(actual.usage&AHARDWAREBUFFER_USAGE_PROTECTED_CONTENT),"ahb_description");
    VkAndroidHardwareBufferFormatPropertiesANDROID fp={.sType=VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_FORMAT_PROPERTIES_ANDROID};
    VkAndroidHardwareBufferPropertiesANDROID ap={.sType=VK_STRUCTURE_TYPE_ANDROID_HARDWARE_BUFFER_PROPERTIES_ANDROID,.pNext=&fp};
    VK(vkGetAndroidHardwareBufferPropertiesANDROID(device,ahb,&ap),"ahb_properties");
    if(fp.format!=qi.format)UNSUPPORTED("external_format_only");
    CHECK(ap.allocationSize>=BYTES && ap.allocationSize<=MAX_ALLOC && ap.memoryTypeBits,"ahb_size_or_types");
    VkPhysicalDeviceMemoryProperties mp;
    vkGetPhysicalDeviceMemoryProperties(physical,&mp);
    uint32_t image_type=memtype(&mp,ap.memoryTypeBits,0);
    if(image_type==UINT32_MAX)UNSUPPORTED("ordinary_image_memory");
    VkExternalMemoryImageCreateInfo ext_image={.sType=VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO,
        .pNext=compression?&control:NULL,.handleTypes=type};
    VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.pNext=&ext_image,.imageType=qi.type,.format=qi.format,
        .extent={W,H,1},.mipLevels=1,.arrayLayers=1,.samples=VK_SAMPLE_COUNT_1_BIT,.tiling=qi.tiling,.usage=qi.usage,
        .sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
    CREATE(vkCreateImage(device,&ci,NULL,&image),image,"image");
    // AHB dimensions, allocation size and memory types come from the AHB APIs.
    // No image memory requirements or layout queries occur before binding.
    VkMemoryDedicatedAllocateInfo dedicated={.sType=VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO,.image=image};
    VkImportAndroidHardwareBufferInfoANDROID imported={.sType=VK_STRUCTURE_TYPE_IMPORT_ANDROID_HARDWARE_BUFFER_INFO_ANDROID,
        .pNext=&dedicated,.buffer=ahb};
    VkMemoryAllocateInfo image_mem={.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,.pNext=&imported,
        .allocationSize=ap.allocationSize,.memoryTypeIndex=image_type};
    CREATE(vkAllocateMemory(device,&image_mem,NULL,&imem),imem,"dedicated_import");
    allocation_ok=1;
    VK(vkBindImageMemory(device,image,imem,0),"bind_image");
    bound=1;
    VkImageSubresource sub={VK_IMAGE_ASPECT_COLOR_BIT,0,0};
    VkSubresourceLayout core={0};
    vkGetImageSubresourceLayout(device,image,&sub,&core);
    CHECK(core.rowPitch==(VkDeviceSize)actual.stride*4 && core.offset<=ap.allocationSize &&
          core.size<=ap.allocationSize-core.offset && core.rowPitch<=core.size/H,"layout_range");
    if(compression){
        VkImageSubresource2EXT sr={.sType=VK_STRUCTURE_TYPE_IMAGE_SUBRESOURCE_2_EXT,.imageSubresource=sub};
        VkImageCompressionPropertiesEXT props={.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_PROPERTIES_EXT,
           .imageCompressionFlags=0x5a5a5a5a,.imageCompressionFixedRateFlags=0xa5a5a5a5};
        VkSubresourceLayout2EXT ext={.sType=VK_STRUCTURE_TYPE_SUBRESOURCE_LAYOUT_2_EXT,.pNext=&props};
        vkGetImageSubresourceLayout2EXT(device,image,&sr,&ext);
        CHECK(ext.subresourceLayout.offset==core.offset && ext.subresourceLayout.rowPitch==core.rowPitch &&
              ext.subresourceLayout.size==core.size && props.imageCompressionFlags==VK_IMAGE_COMPRESSION_DISABLED_EXT &&
              props.imageCompressionFixedRateFlags==VK_IMAGE_COMPRESSION_FIXED_RATE_NONE_EXT,"layout_ext");
    }
    layout_ok=1;
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=CAP,.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                           .sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    CREATE(vkCreateBuffer(device,&bi,NULL,&stage),stage,"staging_buffer");
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(device,stage,&req);
    CHECK(req.size>=CAP && req.size<=MAX_ALLOC,"staging_size");
    uint32_t stage_type=memtype(&mp,req.memoryTypeBits,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if(stage_type==UINT32_MAX)UNSUPPORTED("coherent_staging_memory");
    VkMemoryAllocateInfo stage_mem={.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,.allocationSize=req.size,.memoryTypeIndex=stage_type};
    CREATE(vkAllocateMemory(device,&stage_mem,NULL,&bmem),bmem,"staging_memory");
    VK(vkBindBufferMemory(device,stage,bmem,0),"bind_staging");
    CREATE(vkMapMemory(device,bmem,0,CAP,0,&mapped),mapped,"map_staging");
    CHECK(mapped,"staging_pointer");
    memset(mapped,0xa7,CAP);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    CREATE(vkCreateCommandPool(device,&pc,NULL,&pool),pool,"pool");
    VkCommandBufferAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,
                                    .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device,&ai,&cmd),"commands");
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&begin),"begin");
    // The newly allocated image has no prior producer or external content.
    VkImageMemoryBarrier barrier={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
        .dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.oldLayout=VK_IMAGE_LAYOUT_UNDEFINED,.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
        .srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
        .image=image,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    const VkClearColorValue color={.float32={1.f,0.f,1.f,1.f}};
    vkCmdClearColorImage(cmd,image,barrier.newLayout,&color,1,&barrier.subresourceRange);
    barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
    barrier.dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT;
    barrier.oldLayout=barrier.newLayout;
    barrier.newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    VkBufferImageCopy copy={.bufferOffset=GUARD,.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1},.imageExtent={W,H,1}};
    vkCmdCopyImageToBuffer(cmd,image,barrier.newLayout,stage,1,&copy);
    VkMemoryBarrier host={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&host,0,NULL,0,NULL);
    VK(vkEndCommandBuffer(cmd),"end");
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    CREATE(vkCreateFence(device,&fi,NULL,&fence),fence,"fence");
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue,1,&si,fence),"submit");
    pending=1;
    VK(vkWaitForFences(device,1,&fence,VK_TRUE,10000000000ull),"wait_fence");
    pending=0;fenced=1;
    const unsigned char *data=mapped;
    const unsigned char expected[4]={255,0,255,255};
    for(unsigned i=0;i<GUARD;i++)CHECK(data[i]==0xa7 && data[GUARD+BYTES+i]==0xa7,"readback_guard");
    for(unsigned i=0;i<W*H;i++){
        CHECK(!memcmp(data+GUARD+4*i,expected,4),"pixel");
        pixels++;
    }
    VkSubresourceLayout after={0};
    vkGetImageSubresourceLayout(device,image,&sub,&after);
    CHECK(core.offset==after.offset && core.rowPitch==after.rowPitch && core.size==after.size,"layout_drift");
    result=0;
    reason="verified";
done:
    // Never unmap, destroy or free in-flight resources on a timeout.
    if(!pending){
        if(fence && vkDestroyFence)vkDestroyFence(device,fence,NULL);
        if(pool && vkDestroyCommandPool)vkDestroyCommandPool(device,pool,NULL);
        if(mapped && vkUnmapMemory)vkUnmapMemory(device,bmem);
        if(stage && vkDestroyBuffer)vkDestroyBuffer(device,stage,NULL);
        if(bmem && vkFreeMemory)vkFreeMemory(device,bmem,NULL);
        if(image && vkDestroyImage)vkDestroyImage(device,image,NULL);
        if(imem && vkFreeMemory)vkFreeMemory(device,imem,NULL);
        if(ahb)AHardwareBuffer_release(ahb);
        if(device && vkDestroyDevice)vkDestroyDevice(device,NULL);
        if(instance && vkDestroyInstance)vkDestroyInstance(instance,NULL);
    }
    free(extensions);
    printf("{\"passed\":%s,\"status\":\"%s\",\"reason\":\"%s\",\"interface\":\"%s\",\"vkResult\":%d,"
           "\"imported\":%s,\"bound\":%s,\"layout\":%s,\"extLayout\":%s,\"fence\":%s,\"verifiedPixels\":%u}\n",
           result==0?"true":"false",result==0?"pass":result==77?"unsupported":"fail",reason,mode,(int)vr,
           allocation_ok?"true":"false",bound?"true":"false",layout_ok?"true":"false",
           compression&&layout_ok?"true":"false",fenced?"true":"false",pixels);
    fflush(stdout);
    if(pending)_exit(result);
    return result;
}
