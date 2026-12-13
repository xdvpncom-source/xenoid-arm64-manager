// SPDX-License-Identifier: MIT
// Exercise VK_EXT_image_compression_control through the public Vulkan API.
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
 X(GetPhysicalDeviceImageFormatProperties2) X(GetPhysicalDeviceQueueFamilyProperties) X(GetPhysicalDeviceProperties) \
 X(GetPhysicalDeviceMemoryProperties) X(CreateDevice) X(GetDeviceProcAddr)
#define DEVICE_PROCS(X) \
 X(DestroyDevice) X(GetDeviceQueue) X(CreateImage) X(GetImageSubresourceLayout2EXT) X(DestroyImage) \
 X(GetImageMemoryRequirements) X(CreateBuffer) X(GetBufferMemoryRequirements) X(BindImageMemory) X(BindBufferMemory) \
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
static unsigned cases, layouts, raw_bytes, transferred, fences, nonzero_mips, nonzero_layers;
static unsigned checks_by_request[7];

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

// Distinct guard values catch an implementation that simply ignores pNext.
static VkImageCompressionPropertiesEXT poison(void) {
    return (VkImageCompressionPropertiesEXT){.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_PROPERTIES_EXT,
      .imageCompressionFlags=0x5a5a5a5a, .imageCompressionFixedRateFlags=0xa5a5a5a5};
}
static void uncompressed(VkImageCompressionPropertiesEXT props) {
    CHECK(props.sType==VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_PROPERTIES_EXT && !props.pNext);
    CHECK(props.imageCompressionFlags==VK_IMAGE_COMPRESSION_DISABLED_EXT);
    CHECK(props.imageCompressionFixedRateFlags==VK_IMAGE_COMPRESSION_FIXED_RATE_NONE_EXT);
}
static VkImageCompressionControlEXT request(unsigned i,VkImageCompressionFixedRateFlagsEXT *r) {
    VkImageCompressionControlEXT ctl={.sType=VK_STRUCTURE_TYPE_IMAGE_COMPRESSION_CONTROL_EXT};
    *r = 0;
    switch(i) {
        case 0: case 1: ctl.flags=VK_IMAGE_COMPRESSION_DEFAULT_EXT; break;
        case 2: ctl.flags=VK_IMAGE_COMPRESSION_DISABLED_EXT; break;
        case 3: ctl.flags=VK_IMAGE_COMPRESSION_FIXED_RATE_DEFAULT_EXT; break;
        case 4: case 5: case 6:
            ctl.flags=VK_IMAGE_COMPRESSION_FIXED_RATE_EXPLICIT_EXT;
            ctl.compressionControlPlaneCount=1;
            *r=i==4 ? VK_IMAGE_COMPRESSION_FIXED_RATE_NONE_EXT :
               i==5 ? VK_IMAGE_COMPRESSION_FIXED_RATE_4BPC_BIT_EXT :
               VK_IMAGE_COMPRESSION_FIXED_RATE_1BPC_BIT_EXT|VK_IMAGE_COMPRESSION_FIXED_RATE_8BPC_BIT_EXT;
            ctl.pFixedRateFlags=r;
            break;
        default: CHECK(0);
    }
    return ctl;
}
typedef struct { VkFormat fmt; unsigned bytes; } Format;
static void check_case(Format fmt,VkImageTiling tiling,unsigned request_index) {
    VkImageCompressionFixedRateFlagsEXT flags;
    VkImageCompressionControlEXT control=request(request_index,&flags);
    const void *input=request_index ? &control : NULL;
    const VkImageUsageFlags use=VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    VkPhysicalDeviceImageFormatInfo2 qi={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,
       .pNext=input,.type=VK_IMAGE_TYPE_2D,.format=fmt.fmt,.tiling=tiling,.usage=use};
    VkImageCompressionPropertiesEXT properties=poison();
    VkImageFormatProperties2 qp={.sType=VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2,.pNext=&properties};
    VK(vkGetPhysicalDeviceImageFormatProperties2(physical,&qi,&qp));
    uncompressed(properties);
    const unsigned w=13,h=7;
    const unsigned nlevels=qp.imageFormatProperties.maxMipLevels>=2 ? 2 : 1;
    const unsigned nlayers=qp.imageFormatProperties.maxArrayLayers>=2 ? 2 : 1;
    CHECK(qp.imageFormatProperties.maxExtent.width>=w && qp.imageFormatProperties.maxExtent.height>=h);
    CHECK(qp.imageFormatProperties.sampleCounts & VK_SAMPLE_COUNT_1_BIT);
    CHECK(qp.imageFormatProperties.maxMipLevels>=nlevels && qp.imageFormatProperties.maxArrayLayers>=nlayers);
    if(tiling==VK_IMAGE_TILING_OPTIMAL)CHECK(nlevels==2 && nlayers==2);

    VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.pNext=input,.imageType=qi.type,.format=fmt.fmt,
       .extent={w,h,1},.mipLevels=nlevels,.arrayLayers=nlayers,.samples=VK_SAMPLE_COUNT_1_BIT,
       .tiling=tiling,.usage=use,.sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
    VkImage image;
    VK(vkCreateImage(device,&ci,NULL,&image));
    VkMemoryRequirements imreq;
    vkGetImageMemoryRequirements(device,image,&imreq);
    VkDeviceMemory imem=allocate(imreq);
    VK(vkBindImageMemory(device,image,imem,0));
    enum { SLICE=4096, MAX_REGIONS=4, READBACK=SLICE*MAX_REGIONS, SIZE=2*READBACK };
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=SIZE,.sharingMode=VK_SHARING_MODE_EXCLUSIVE,
       .usage=VK_BUFFER_USAGE_TRANSFER_SRC_BIT|VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    VkBuffer buffer;
    VK(vkCreateBuffer(device,&bi,NULL,&buffer));
    VkMemoryRequirements breq;
    vkGetBufferMemoryRequirements(device,buffer,&breq);
    VkDeviceMemory bmem=allocate(breq);
    VK(vkBindBufferMemory(device,buffer,bmem,0));
    void *base;
    VK(vkMapMemory(device,bmem,0,SIZE,0,&base));
    unsigned char *data=base;
    memset(data,0xce,SIZE);
    VkBufferImageCopy in[MAX_REGIONS],out[MAX_REGIONS];
    unsigned count=0;
    for(unsigned layer=0;layer<nlayers;layer++)for(unsigned mip=0;mip<nlevels;mip++){
        CHECK(count<MAX_REGIONS);
        unsigned len=(w>>mip)*(h>>mip)*fmt.bytes;
        CHECK(len>0 && len<SLICE);
        in[count]=(VkBufferImageCopy){.bufferOffset=count*SLICE,.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,mip,layer,1},
          .imageExtent={w>>mip,h>>mip,1}};
        out[count]=in[count];out[count].bufferOffset+=READBACK;
        for(unsigned j=0;j<len;j++)data[count*SLICE+j]=(unsigned char)(j*67+layer*101+mip*23+cases*31+13);
        count++;
    }

    VkCommandBufferAllocateInfo ac={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,
       .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device,&ac,&cmd));
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&begin));
    VkImageMemoryBarrier barrier={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
       .dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.oldLayout=VK_IMAGE_LAYOUT_UNDEFINED,.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
       .srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.image=image,
       .subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,nlevels,0,nlayers}};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    vkCmdCopyBufferToImage(cmd,buffer,image,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,count,in);
    barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;barrier.dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT;
    barrier.oldLayout=barrier.newLayout;barrier.newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    vkCmdCopyImageToBuffer(cmd,image,VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,buffer,count,out);
    barrier.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT|VK_ACCESS_TRANSFER_READ_BIT;
    barrier.dstAccessMask=VK_ACCESS_HOST_READ_BIT;
    barrier.oldLayout=barrier.newLayout;barrier.newLayout=VK_IMAGE_LAYOUT_GENERAL;
    VkMemoryBarrier host={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&host,0,NULL,1,&barrier);
    VK(vkEndCommandBuffer(cmd));
    VkFence fence;
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK(vkCreateFence(device,&fi,NULL,&fence));
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue,1,&si,fence));
    VK(vkWaitForFences(device,1,&fence,VK_TRUE,5000000000ull));
    ++fences;
    vkDestroyFence(device,fence,NULL);
    vkFreeCommandBuffers(device,pool,1,&cmd);

    void *mapped=NULL;
    if(tiling==VK_IMAGE_TILING_LINEAR)VK(vkMapMemory(device,imem,0,VK_WHOLE_SIZE,0,&mapped));
    for(unsigned i=0;i<count;i++){
        unsigned row=in[i].imageExtent.width*fmt.bytes;
        unsigned height=in[i].imageExtent.height;
        CHECK(!memcmp(data+in[i].bufferOffset,data+out[i].bufferOffset,row*height));
        for(unsigned j=row*height;j<SLICE;j++)CHECK(data[out[i].bufferOffset+j]==0xce);
        transferred+=row*height;
        VkImageSubresource2EXT sub={.sType=VK_STRUCTURE_TYPE_IMAGE_SUBRESOURCE_2_EXT,.imageSubresource={
           VK_IMAGE_ASPECT_COLOR_BIT,in[i].imageSubresource.mipLevel,in[i].imageSubresource.baseArrayLayer}};
        VkImageCompressionPropertiesEXT current=poison();
        VkSubresourceLayout2EXT layout={.sType=VK_STRUCTURE_TYPE_SUBRESOURCE_LAYOUT_2_EXT,.pNext=&current};
        vkGetImageSubresourceLayout2EXT(device,image,&sub,&layout);
        uncompressed(current);
        ++layouts;
        nonzero_mips+=(sub.imageSubresource.mipLevel!=0);
        nonzero_layers+=(sub.imageSubresource.arrayLayer!=0);
        // Only linear image layout fields are defined.
        if(tiling==VK_IMAGE_TILING_LINEAR){
            VkSubresourceLayout l=layout.subresourceLayout;
            CHECK(l.rowPitch>=row && l.offset<imreq.size && l.rowPitch<=imreq.size);
            for(unsigned y=0;y<height;y++){
                VkDeviceSize off=l.offset+y*l.rowPitch;
                CHECK(off<=imreq.size-row);
                CHECK(!memcmp((const unsigned char*)mapped+off,data+in[i].bufferOffset+row*y,row));
            }
            raw_bytes+=row*height;
        }
    }
    if(mapped)vkUnmapMemory(device,imem);
    vkUnmapMemory(device,bmem);
    vkDestroyImage(device,image,NULL);
    vkDestroyBuffer(device,buffer,NULL);
    vkFreeMemory(device,bmem,NULL);
    vkFreeMemory(device,imem,NULL);
    ++checks_by_request[request_index];++cases;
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
    if(!match){
       printf("{\"passed\":false,\"reason\":\"extension_absent\",\"interface\":\"%s\"}\n",mode);
       vkDestroyInstance(instance,NULL);
       return 77;
    }
    CHECK(match==1);
    VkPhysicalDeviceImageCompressionControlFeaturesEXT features={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_COMPRESSION_CONTROL_FEATURES_EXT};
    VkPhysicalDeviceFeatures2 available={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&features};
    vkGetPhysicalDeviceFeatures2(physical,&available);
    CHECK(features.imageCompressionControl==VK_TRUE);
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
    VkDeviceCreateInfo dc={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.pNext=&features,.queueCreateInfoCount=1,.pQueueCreateInfos=&qci,
         .enabledExtensionCount=1,.ppEnabledExtensionNames=&name};
    VK(vkCreateDevice(physical,&dc,NULL,&device));
#define LOAD_D(n) vk##n=(PFN_vk##n)vkGetDeviceProcAddr(device,"vk"#n); CHECK(vk##n);
    DEVICE_PROCS(LOAD_D)
    vkGetDeviceQueue(device,q,0,&queue);
    CHECK(queue);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    VK(vkCreateCommandPool(device,&pc,NULL,&pool));
    const Format formats[]={{VK_FORMAT_R8_UNORM,1},{VK_FORMAT_R8G8B8A8_UNORM,4},{VK_FORMAT_B8G8R8A8_UNORM,4},{VK_FORMAT_R16G16B16A16_UNORM,8}};
    const VkImageTiling modes[]={VK_IMAGE_TILING_LINEAR,VK_IMAGE_TILING_OPTIMAL};
    for(unsigned f=0;f<4;f++)for(unsigned t=0;t<2;t++)for(unsigned i=0;i<7;i++)check_case(formats[f],modes[t],i);
    for(unsigned i=0;i<7;i++)CHECK(checks_by_request[i]==8);
    CHECK(cases==56 && fences==56 && nonzero_mips && nonzero_layers && raw_bytes && transferred);
    vkDestroyCommandPool(device,pool,NULL);
    vkDestroyDevice(device,NULL);
    vkDestroyInstance(instance,NULL);
    printf("{\"passed\":true,\"interface\":\"%s\",\"cpu\":true,\"extension\":true,\"feature\":true,"
           "\"fixedRate\":false,\"compressionDisabled\":true,\"formats\":4,\"requests\":7,\"cases\":%u,"
           "\"fences\":%u,\"layouts\":%u,\"nonzeroMipChecks\":%u,\"nonzeroLayerChecks\":%u,"
           "\"transferredBytes\":%u,\"linearMappedBytes\":%u}\n",
           mode,cases,fences,layouts,nonzero_mips,nonzero_layers,transferred,raw_bytes);
    return 0;
}
