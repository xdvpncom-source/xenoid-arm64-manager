// SPDX-License-Identifier: MIT
// Inspect linear subresources before/after binding, then verify bounded transfers.
// No device or driver IDs are read back or logged. CPU path only.
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

#define CHECK(c) do { if (!(c)) { fprintf(stderr, "failed line %d: %s\n", __LINE__, #c); exit(1); } } while (0)
#define VK(c) do { VkResult rc_ = (c); if (rc_ != VK_SUCCESS) { fprintf(stderr, "failed line %d: %s, VkResult %d\n", __LINE__, #c, rc_); exit(1); } } while (0)
#define INSTANCE_PROCS(X) \
 X(DestroyInstance) X(EnumeratePhysicalDevices) X(EnumerateDeviceExtensionProperties) X(GetPhysicalDeviceFeatures2) \
 X(GetPhysicalDeviceFormatProperties) X(GetPhysicalDeviceImageFormatProperties2) X(GetPhysicalDeviceQueueFamilyProperties) X(GetPhysicalDeviceProperties) \
 X(GetPhysicalDeviceMemoryProperties) X(CreateDevice) X(GetDeviceProcAddr)
#define DEVICE_PROCS(X) \
 X(DestroyDevice) X(GetDeviceQueue) X(CreateImage) X(GetImageSubresourceLayout) X(DestroyImage) \
 X(GetImageMemoryRequirements2) X(CreateBuffer) X(GetBufferMemoryRequirements) X(BindImageMemory2) X(BindBufferMemory) \
 X(MapMemory) X(UnmapMemory) X(AllocateMemory) X(FreeMemory) X(DestroyBuffer) X(CreateCommandPool) X(DestroyCommandPool) \
 X(AllocateCommandBuffers) X(FreeCommandBuffers) X(BeginCommandBuffer) X(EndCommandBuffer) X(CmdPipelineBarrier) \
 X(CmdCopyBufferToImage) X(CmdCopyImageToBuffer) X(QueueSubmit) X(CreateFence) X(WaitForFences) X(DestroyFence)
#define DECLARE(n) static PFN_vk##n vk##n;
INSTANCE_PROCS(DECLARE)
DEVICE_PROCS(DECLARE)
static VkPhysicalDevice physical;
static VkDevice device;
static VkQueue queue;
static VkCommandPool pool;
static VkPhysicalDeviceMemoryProperties mem;
static VkDeviceMemory allocate(VkMemoryRequirements req) {
    unsigned type = 0;
    VkMemoryPropertyFlags required = VK_MEMORY_PROPERTY_HOST_COHERENT_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
    for (; type < mem.memoryTypeCount; ++type)
        if ((req.memoryTypeBits & (1u << type)) && (mem.memoryTypes[type].propertyFlags & required) == required) break;
    CHECK(type < mem.memoryTypeCount && req.size > 0 && req.size < 16u * 1024u * 1024u);
    VkMemoryAllocateInfo ai = {.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize=req.size, .memoryTypeIndex=type};
    VkDeviceMemory m;
    VK(vkAllocateMemory(device,&ai,NULL,&m));
    return m;
}

static PFN_vkGetImageSubresourceLayout2EXT vkGetImageSubresourceLayout2EXT;
// The following direct checks run before any CPU reading of mapped image bytes.
static int compression;
static unsigned images,queries,ext_queries,invalid,unstable,overlap,plane_cases,disjoint_cases;
static unsigned checked_bytes, verified_uploads, levels_checked, layers_checked, depth_checked;
typedef struct {
    VkFormat format;
    unsigned planes, bytes, block;
    VkImageType type;
    VkExtent3D extent;
    unsigned levels,layers;
    int disjoint;
} Spec;
typedef struct {
    VkImageSubresource sub;
    VkSubresourceLayout before, after;
    VkExtent3D extent;
    unsigned bytes,rows,memory_index;
} Region;
enum { MAX_REGIONS=12, STRIDE=4096, TOTAL=MAX_REGIONS*STRIDE };
static unsigned shr(unsigned n,unsigned shift) { return n>>shift ? n>>shift : 1; }
static int same(VkSubresourceLayout a,VkSubresourceLayout b,Spec spec){
    return a.size==b.size && a.offset==b.offset && a.rowPitch==b.rowPitch &&
           (spec.layers==1 || a.arrayPitch==b.arrayPitch) && (spec.type!=VK_IMAGE_TYPE_3D || a.depthPitch==b.depthPitch);
}
static VkSubresourceLayout query(VkImage image, VkImageSubresource sub, Spec spec){
    VkSubresourceLayout core={0};
    vkGetImageSubresourceLayout(device,image,&sub,&core);
    ++queries;
    if(compression){
        VkImageSubresource2EXT s={.sType=VK_STRUCTURE_TYPE_IMAGE_SUBRESOURCE_2_EXT,.imageSubresource=sub};
        VkImageCompressionPropertiesEXT props={.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_PROPERTIES_EXT,
              .imageCompressionFlags=0x5a5a5a5a,.imageCompressionFixedRateFlags=0xa5a5a5a5};
        VkSubresourceLayout2EXT output={.sType=VK_STRUCTURE_TYPE_SUBRESOURCE_LAYOUT_2_EXT,.pNext=&props};
        vkGetImageSubresourceLayout2EXT(device,image,&s,&output);
        CHECK(props.imageCompressionFlags==VK_IMAGE_COMPRESSION_DISABLED_EXT);
        CHECK(props.imageCompressionFixedRateFlags==VK_IMAGE_COMPRESSION_FIXED_RATE_NONE_EXT);
        CHECK(same(core,output.subresourceLayout,spec));
        ++ext_queries;
    }
    return core;
}
static int valid(Region r,VkDeviceSize limit){
    const VkSubresourceLayout a=r.after;
    if(!a.size || a.offset>limit || a.size>limit-a.offset || a.rowPitch<r.bytes || a.rowPitch>a.size/r.rows) return 0;
    const VkDeviceSize first=a.rowPitch*r.rows;
    if(r.extent.depth>1 && (a.depthPitch<first || a.depthPitch>a.size/r.extent.depth))return 0;
    return 1;
}
static void upload(VkImage image,Spec spec,Region *r,unsigned count,VkDeviceMemory *imem,unsigned nmem){
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=TOTAL,.usage=VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                           .sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer input;
    VK(vkCreateBuffer(device,&bi,NULL,&input));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(device,input,&req);
    VkDeviceMemory bmem=allocate(req);
    VK(vkBindBufferMemory(device,input,bmem,0));
    void *base;
    VK(vkMapMemory(device,bmem,0,TOTAL,0,&base));
    unsigned char *data=base;
    memset(data,0xce,TOTAL);
    VkBufferImageCopy copy[MAX_REGIONS];
    for(unsigned i=0;i<count;i++){
        unsigned len=r[i].bytes*r[i].rows*r[i].extent.depth;
        CHECK(len && len<=STRIDE);
        copy[i]=(VkBufferImageCopy){.bufferOffset=i*STRIDE,.imageSubresource={r[i].sub.aspectMask,r[i].sub.mipLevel,r[i].sub.arrayLayer,1},
                                    .imageExtent=r[i].extent};
        for(unsigned j=0;j<len;j++)data[i*STRIDE+j]=(unsigned char)(31*images+71*i+37*j+19);
    }
    VkCommandBufferAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,
                                    .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device,&ai,&cmd));
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&begin));
    VkImageMemoryBarrier barrier={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
        .srcAccessMask=0,.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
        .oldLayout=VK_IMAGE_LAYOUT_UNDEFINED,.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
        .srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
        .image=image,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,spec.levels,0,spec.layers}};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    vkCmdCopyBufferToImage(cmd,input,image,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,count,copy);
    barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;
    barrier.dstAccessMask=VK_ACCESS_HOST_READ_BIT;
    barrier.oldLayout=barrier.newLayout;
    barrier.newLayout=VK_IMAGE_LAYOUT_GENERAL;
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,0,NULL,0,NULL,1,&barrier);
    VK(vkEndCommandBuffer(cmd));
    VkFence fence;
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK(vkCreateFence(device,&fi,NULL,&fence));
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue,1,&si,fence));
    VK(vkWaitForFences(device,1,&fence,VK_TRUE,5000000000ull));
    void *mapped[3];
    for(unsigned i=0;i<nmem;i++)VK(vkMapMemory(device,imem[i],0,VK_WHOLE_SIZE,0,&mapped[i]));
    for(unsigned i=0;i<count;i++){
        const Region *it=&r[i];
        const unsigned char *a=mapped[it->memory_index];
        for(unsigned z=0;z<it->extent.depth;z++)for(unsigned y=0;y<it->rows;y++){
            VkDeviceSize off=it->after.offset + y*it->after.rowPitch + (z ? z*it->after.depthPitch : 0);
            CHECK(off>=it->after.offset && off<=it->after.offset+it->after.size-it->bytes);
            size_t k=i*STRIDE+(z*it->rows+y)*it->bytes;
            CHECK(k+it->bytes<=TOTAL);
            if(memcmp(a+off,data+k,it->bytes)) {
                fprintf(stderr,"mismatch format=%d mip=%u layer=%u aspect=%u y=%u z=%u\n",spec.format,it->sub.mipLevel,it->sub.arrayLayer,it->sub.aspectMask,y,z);
                exit(1);
            }
            checked_bytes+=it->bytes;
        }
    }
    for(unsigned i=0;i<nmem;i++)vkUnmapMemory(device,imem[i]);
    vkDestroyFence(device,fence,NULL);
    vkFreeCommandBuffers(device,pool,1,&cmd);
    vkUnmapMemory(device,bmem);
    vkDestroyBuffer(device,input,NULL);
    vkFreeMemory(device,bmem,NULL);
    ++verified_uploads;
}
static void test(Spec spec){
    VkImageCompressionControlEXT ctl={.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_CONTROL_EXT,.flags=VK_IMAGE_COMPRESSION_DISABLED_EXT};
    VkPhysicalDeviceImageFormatInfo2 qi={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,.format=spec.format,
        .pNext=compression?&ctl:NULL,.type=spec.type,.tiling=VK_IMAGE_TILING_LINEAR,
        .usage=VK_IMAGE_USAGE_TRANSFER_SRC_BIT|VK_IMAGE_USAGE_TRANSFER_DST_BIT,.flags=spec.disjoint?VK_IMAGE_CREATE_DISJOINT_BIT:0};
    VkImageFormatProperties2 info={.sType=VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2};
    VK(vkGetPhysicalDeviceImageFormatProperties2(physical,&qi,&info));
    CHECK(info.imageFormatProperties.maxMipLevels>=spec.levels && info.imageFormatProperties.maxArrayLayers>=spec.layers);
    CHECK(info.imageFormatProperties.maxExtent.width>=spec.extent.width && info.imageFormatProperties.maxExtent.height>=spec.extent.height &&
          info.imageFormatProperties.maxExtent.depth>=spec.extent.depth && (info.imageFormatProperties.sampleCounts&VK_SAMPLE_COUNT_1_BIT));
    if(spec.disjoint){
        VkFormatProperties fps={0};
        vkGetPhysicalDeviceFormatProperties(physical,spec.format,&fps);
        CHECK(fps.linearTilingFeatures&VK_FORMAT_FEATURE_DISJOINT_BIT);
    }
    VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.pNext=qi.pNext,.imageType=qi.type,.format=spec.format,.flags=qi.flags,
        .extent=spec.extent,.mipLevels=spec.levels,.arrayLayers=spec.layers,.samples=VK_SAMPLE_COUNT_1_BIT,.tiling=qi.tiling,.usage=qi.usage,
        .sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
    VkImage image;
    VK(vkCreateImage(device,&ci,NULL,&image));
    unsigned count=0;
    Region region[MAX_REGIONS]={0};
    for(unsigned p=0;p<spec.planes;p++)for(unsigned a=0;a<spec.layers;a++)for(unsigned m=0;m<spec.levels;m++){
        CHECK(count<MAX_REGIONS);
        Region *r=&region[count++];
        r->sub=(VkImageSubresource){spec.planes==1?VK_IMAGE_ASPECT_COLOR_BIT:VK_IMAGE_ASPECT_PLANE_0_BIT<<p,m,a};
        r->memory_index=spec.disjoint?p:0;
        r->extent=(VkExtent3D){shr(spec.extent.width,m+(p>0)),shr(spec.extent.height,m+(p>0)),shr(spec.extent.depth,m)};
        r->rows=(r->extent.height+spec.block-1)/spec.block;
        unsigned elem=(spec.planes==2 && p==1)?2:spec.bytes;
        r->bytes=elem*((r->extent.width+spec.block-1)/spec.block);
        r->before=query(image,r->sub,spec);
        levels_checked+=m>0;layers_checked+=a>0;depth_checked+=r->extent.depth>1;
    }
    VkDeviceMemory imem[3];
    VkDeviceSize limits[3];
    const unsigned nmem=spec.disjoint?spec.planes:1;
    VkBindImagePlaneMemoryInfo plane[3];
    VkBindImageMemoryInfo bind[3];
    for(unsigned p=0;p<nmem;p++){
        VkImagePlaneMemoryRequirementsInfo n={.sType=VK_STRUCTURE_TYPE_IMAGE_PLANE_MEMORY_REQUIREMENTS_INFO,.planeAspect=VK_IMAGE_ASPECT_PLANE_0_BIT<<p};
        VkImageMemoryRequirementsInfo2 in={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_REQUIREMENTS_INFO_2,.image=image,.pNext=spec.disjoint?&n:NULL};
        VkMemoryRequirements2 req={.sType=VK_STRUCTURE_TYPE_MEMORY_REQUIREMENTS_2};
        vkGetImageMemoryRequirements2(device,&in,&req);
        imem[p]=allocate(req.memoryRequirements);
        limits[p]=req.memoryRequirements.size;
        plane[p]=(VkBindImagePlaneMemoryInfo){.sType=VK_STRUCTURE_TYPE_BIND_IMAGE_PLANE_MEMORY_INFO,.planeAspect=n.planeAspect};
        bind[p]=(VkBindImageMemoryInfo){.sType=VK_STRUCTURE_TYPE_BIND_IMAGE_MEMORY_INFO,.pNext=spec.disjoint?&plane[p]:NULL,.image=image,.memory=imem[p]};
    }
    VK(vkBindImageMemory2(device,nmem,bind));
    unsigned errors=invalid+unstable+overlap;
    for(unsigned i=0;i<count;i++){
        Region *r=&region[i];
        r->after=query(image,r->sub,spec);
        if(!same(r->before,r->after,spec))++unstable;
        if(!valid(*r,limits[r->memory_index])){++invalid;continue;}
        for(unsigned j=0;j<i;j++){
            const Region *s=&region[j];
            if(s->memory_index!=r->memory_index || !valid(*s,limits[s->memory_index]))continue;
            if(r->after.offset<s->after.offset+s->after.size && s->after.offset<r->after.offset+r->after.size)++overlap;
        }
    }
    if(invalid+unstable+overlap==errors)upload(image,spec,region,count,imem,nmem);
    vkDestroyImage(device,image,NULL);
    for(unsigned p=0;p<nmem;p++)vkFreeMemory(device,imem[p],NULL);
    ++images; plane_cases+=spec.planes>1;disjoint_cases+=spec.disjoint;
}
int main(int argc,char **argv){
    (void)argv;
    if(argc!=1) return 64;
    alarm(80);
    void *lib=dlopen("libvulkan.so",RTLD_NOW|RTLD_LOCAL);
    CHECK(lib);
    PFN_vkGetInstanceProcAddr get=(PFN_vkGetInstanceProcAddr)dlsym(lib,"vkGetInstanceProcAddr");
    CHECK(get);
    PFN_vkCreateInstance create=(PFN_vkCreateInstance)get(NULL,"vkCreateInstance");
    CHECK(create);
    VkApplicationInfo ai={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.pApplicationName="Compression control test",.apiVersion=VK_API_VERSION_1_2};
    VkInstanceCreateInfo ii={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&ai};
    VkInstance instance;
    VK(create(&ii,NULL,&instance));
#define LOAD_I(n) vk##n=(PFN_vk##n)get(instance,"vk"#n); CHECK(vk##n);
    INSTANCE_PROCS(LOAD_I)
    uint32_t count=0;
    VK(vkEnumeratePhysicalDevices(instance,&count,NULL));
    CHECK(count==1);
    VK(vkEnumeratePhysicalDevices(instance,&count,&physical));
    VkPhysicalDeviceProperties pd;
    vkGetPhysicalDeviceProperties(physical,&pd);
    CHECK(pd.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU);
    uint32_t n=0;
    VK(vkEnumerateDeviceExtensionProperties(physical,NULL,&n,NULL));
    CHECK(n>0 && n<2048);
    VkExtensionProperties *extensions=calloc(n,sizeof(*extensions));CHECK(extensions);
    VK(vkEnumerateDeviceExtensionProperties(physical,NULL,&n,extensions));
    const char *name=VK_EXT_IMAGE_COMPRESSION_CONTROL_EXTENSION_NAME;
    unsigned match=0;
    for(uint32_t i=0;i<n;++i)if(!strcmp(extensions[i].extensionName,name)){
       ++match; CHECK(extensions[i].specVersion>=1);
    }
    free(extensions);
    const char *mode="framework-loader";

    CHECK(match<=1);
    compression=match!=0;
    VkPhysicalDeviceImageCompressionControlFeaturesEXT features={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_COMPRESSION_CONTROL_FEATURES_EXT};
    VkPhysicalDeviceSamplerYcbcrConversionFeatures yc={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SAMPLER_YCBCR_CONVERSION_FEATURES,.pNext=compression?&features:NULL};
    VkPhysicalDeviceFeatures2 available={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&yc};
    vkGetPhysicalDeviceFeatures2(physical,&available);
    CHECK(!compression || features.imageCompressionControl);
    CHECK(yc.samplerYcbcrConversion && available.features.textureCompressionETC2 && available.features.textureCompressionASTC_LDR && available.features.textureCompressionBC);
    VkPhysicalDeviceFeatures enabled={.textureCompressionETC2=VK_TRUE,.textureCompressionASTC_LDR=VK_TRUE,.textureCompressionBC=VK_TRUE};
    vkGetPhysicalDeviceMemoryProperties(physical,&mem);
    uint32_t nq=0;
    vkGetPhysicalDeviceQueueFamilyProperties(physical,&nq,NULL);
    CHECK(nq>0 && nq<128);
    VkQueueFamilyProperties family[128];
    vkGetPhysicalDeviceQueueFamilyProperties(physical,&nq,family);
    unsigned q=0;
    for(;q<nq;q++)if(family[q].queueCount>0 && (family[q].queueFlags & VK_QUEUE_GRAPHICS_BIT))break;
    CHECK(q<nq);
    float priority=1.0f;
    VkDeviceQueueCreateInfo qci={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueFamilyIndex=q,.queueCount=1,.pQueuePriorities=&priority};
    VkDeviceCreateInfo dc={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.pNext=&yc,.pEnabledFeatures=&enabled,.queueCreateInfoCount=1,.pQueueCreateInfos=&qci,
         .enabledExtensionCount=match,.ppEnabledExtensionNames=compression?&name:NULL};
    VK(vkCreateDevice(physical,&dc,NULL,&device));
#define LOAD_D(n) vk##n=(PFN_vk##n)vkGetDeviceProcAddr(device,"vk"#n); CHECK(vk##n);
    DEVICE_PROCS(LOAD_D)
    if(compression) { LOAD_D(GetImageSubresourceLayout2EXT) }
    vkGetDeviceQueue(device,q,0,&queue);
    CHECK(queue);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    VK(vkCreateCommandPool(device,&pc,NULL,&pool));

    const Spec specs[]={
       {VK_FORMAT_R8G8B8A8_UNORM,1,4,1,VK_IMAGE_TYPE_2D,{16,8,1},2,2,0},
       {VK_FORMAT_BC1_RGBA_UNORM_BLOCK,1,8,4,VK_IMAGE_TYPE_2D,{16,8,1},2,2,0},
       {VK_FORMAT_ETC2_R8G8B8A8_UNORM_BLOCK,1,16,4,VK_IMAGE_TYPE_2D,{16,8,1},2,2,0},
       {VK_FORMAT_ASTC_4x4_UNORM_BLOCK,1,16,4,VK_IMAGE_TYPE_2D,{16,8,1},2,2,0},
       {VK_FORMAT_R8_UNORM,1,1,1,VK_IMAGE_TYPE_2D,{13,7,1},3,3,0},
       {VK_FORMAT_R8G8B8A8_UNORM,1,4,1,VK_IMAGE_TYPE_3D,{8,8,4},3,1,0},
       {VK_FORMAT_R8_UNORM,1,1,1,VK_IMAGE_TYPE_1D,{19,1,1},3,2,0},
       {VK_FORMAT_G8_B8R8_2PLANE_420_UNORM,2,1,1,VK_IMAGE_TYPE_2D,{16,8,1},1,1,0},
       {VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM,3,1,1,VK_IMAGE_TYPE_2D,{16,8,1},1,1,0},
       {VK_FORMAT_G8_B8R8_2PLANE_420_UNORM,2,1,1,VK_IMAGE_TYPE_2D,{16,8,1},1,1,1},
       {VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM,3,1,1,VK_IMAGE_TYPE_2D,{16,8,1},1,1,1},
    };
    for(unsigned i=0;i<sizeof(specs)/sizeof(specs[0]);i++)test(specs[i]);
    vkDestroyCommandPool(device,pool,NULL);
    vkDestroyDevice(device,NULL);
    vkDestroyInstance(instance,NULL);
    unsigned pass=(images==11 && !invalid && !unstable && !overlap && verified_uploads==images && checked_bytes &&
                   queries==88 && (!compression || ext_queries==queries));
    printf("{\"passed\":%s,\"interface\":\"%s\",\"cpu\":true,\"images\":%u,\"multiplanar\":%u,\"disjoint\":%u,"
           "\"coreQueries\":%u,\"extQueries\":%u,\"outOfBounds\":%u,\"layoutChangesAfterBind\":%u,\"overlaps\":%u,"
           "\"nonzeroMips\":%u,\"nonzeroLayers\":%u,\"depthOverOne\":%u,\"uploads\":%u,\"verifiedBytes\":%u}\n",
           pass?"true":"false",mode,images,plane_cases,disjoint_cases,queries,ext_queries,invalid,unstable,overlap,
           levels_checked,layers_checked,depth_checked,verified_uploads,checked_bytes);
    return pass?0:3;
}
