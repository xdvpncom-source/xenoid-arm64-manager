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
static unsigned cases, layouts, fences;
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
// SPDX-License-Identifier: MIT
// Include in the generated sibling of compression_probe.c.
// Bind standard offscreen color attachments, create a render pass, clear a subrect,
// resolve MSAA and check all returned pixels. No surface or swapchain required.
#define ATTACHMENT_PROCS(X) \
 X(CreateImageView) X(DestroyImageView) X(CreateFramebuffer) X(DestroyFramebuffer) \
 X(CreateRenderPass) X(DestroyRenderPass) X(CmdBeginRenderPass) X(CmdEndRenderPass) X(CmdClearAttachments)
ATTACHMENT_PROCS(DECLARE)
static unsigned checked_pixels, multisample_cases;

static void clear_attachment(VkFormat format, VkSampleCountFlagBits samples, unsigned r) {
    enum { W=23, H=11, X=2, Y=3, IX=17, IY=5, LENGTH=W*H*4, CAPACITY=2048 };
    VkImageCompressionFixedRateFlagsEXT flags;
    VkImageCompressionControlEXT ctl=request(r,&flags);
    const void *input=r?&ctl:NULL;
    VkImage image[2];
    VkDeviceMemory imem[2];
    VkImageView view[2];
    VkAttachmentDescription desc[2];
    unsigned count=(samples==VK_SAMPLE_COUNT_1_BIT)?1:2;
    for(unsigned i=0;i<count;i++){
        const VkImageUsageFlags use=VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        VkPhysicalDeviceImageFormatInfo2 qi={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,.pNext=input,
            .format=format,.type=VK_IMAGE_TYPE_2D,.tiling=VK_IMAGE_TILING_OPTIMAL,.usage=use};
        VkImageCompressionPropertiesEXT props=poison();
        VkImageFormatProperties2 info={.sType=VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2,.pNext=&props};
        VK(vkGetPhysicalDeviceImageFormatProperties2(physical,&qi,&info));
        uncompressed(props);
        VkSampleCountFlagBits ns=i?VK_SAMPLE_COUNT_1_BIT:samples;
        CHECK(info.imageFormatProperties.sampleCounts & ns);
        VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.pNext=input,.imageType=qi.type,.format=format,
           .extent={W,H,1},.mipLevels=1,.arrayLayers=1,.samples=ns,.tiling=qi.tiling,.usage=use,
           .sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
        VK(vkCreateImage(device,&ci,NULL,&image[i]));
        VkMemoryRequirements req;
        vkGetImageMemoryRequirements(device,image[i],&req);
        imem[i]=allocate(req);
        VK(vkBindImageMemory(device,image[i],imem[i],0));
        VkImageViewCreateInfo vi={.sType=VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,.image=image[i],.viewType=VK_IMAGE_VIEW_TYPE_2D,
                                  .format=format,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        VK(vkCreateImageView(device,&vi,NULL,&view[i]));
        desc[i]=(VkAttachmentDescription){.format=format,.samples=ns,.loadOp=i?VK_ATTACHMENT_LOAD_OP_DONT_CARE:VK_ATTACHMENT_LOAD_OP_CLEAR,
          .storeOp=VK_ATTACHMENT_STORE_OP_STORE,.stencilLoadOp=VK_ATTACHMENT_LOAD_OP_DONT_CARE,.stencilStoreOp=VK_ATTACHMENT_STORE_OP_DONT_CARE,
          .initialLayout=VK_IMAGE_LAYOUT_UNDEFINED,.finalLayout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    }
    VkAttachmentReference color={.attachment=0,.layout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkAttachmentReference resolve={.attachment=1,.layout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription subpass={.pipelineBindPoint=VK_PIPELINE_BIND_POINT_GRAPHICS,.colorAttachmentCount=1,.pColorAttachments=&color,
                                 .pResolveAttachments=count==2?&resolve:NULL};
    VkRenderPassCreateInfo rpci={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO,.attachmentCount=count,.pAttachments=desc,
                                  .subpassCount=1,.pSubpasses=&subpass};
    VkRenderPass pass;
    VK(vkCreateRenderPass(device,&rpci,NULL,&pass));
    VkFramebufferCreateInfo fci={.sType=VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO,.renderPass=pass,.attachmentCount=count,.pAttachments=view,
                                  .width=W,.height=H,.layers=1};
    VkFramebuffer framebuffer;
    VK(vkCreateFramebuffer(device,&fci,NULL,&framebuffer));
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=CAPACITY,.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                           .sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer output;
    VK(vkCreateBuffer(device,&bi,NULL,&output));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(device,output,&req);
    VkDeviceMemory mem=allocate(req);
    VK(vkBindBufferMemory(device,output,mem,0));
    void *base;
    VK(vkMapMemory(device,mem,0,CAPACITY,0,&base));
    unsigned char *data=base;
    memset(data,0xce,CAPACITY);
    VkCommandBufferAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,
                                    .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device,&ai,&cmd));
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&begin));
    VkClearValue red={.color.float32={1,0,0,1}};
    VkRenderPassBeginInfo render={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,.renderPass=pass,.framebuffer=framebuffer,
               .renderArea={{0,0},{W,H}},.clearValueCount=1,.pClearValues=&red};
    vkCmdBeginRenderPass(cmd,&render,VK_SUBPASS_CONTENTS_INLINE);
    VkClearAttachment blue={.aspectMask=VK_IMAGE_ASPECT_COLOR_BIT,.colorAttachment=0,.clearValue.color.float32={0,0,1,1}};
    VkClearRect rect={.rect={{X,Y},{IX,IY}},.baseArrayLayer=0,.layerCount=1};
    vkCmdClearAttachments(cmd,1,&blue,1,&rect);
    vkCmdEndRenderPass(cmd);
    VkImageMemoryBarrier barrier={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
        .srcAccessMask=VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,.dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT,
        .oldLayout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,.newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
        .srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
        .image=image[count-1],.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&barrier);
    VkBufferImageCopy copy={.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1},.imageExtent={W,H,1}};
    vkCmdCopyImageToBuffer(cmd,image[count-1],VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,output,1,&copy);
    VkMemoryBarrier host={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&host,0,NULL,0,NULL);
    VK(vkEndCommandBuffer(cmd));
    VkFence fence;
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK(vkCreateFence(device,&fi,NULL,&fence));
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue,1,&si,fence));
    VK(vkWaitForFences(device,1,&fence,VK_TRUE,5000000000ull)); ++fences;
    for(unsigned y=0;y<H;y++)for(unsigned x=0;x<W;x++){
        int inner=(x>=X && x<X+IX && y>=Y && y<Y+IY);
        int red_first=(format==VK_FORMAT_R8G8B8A8_UNORM)!=inner;
        const unsigned char expected[4]={red_first?255:0,0,red_first?0:255,255};
        CHECK(!memcmp(data+4*(y*W+x),expected,4)); ++checked_pixels;
    }
    for(unsigned j=LENGTH;j<CAPACITY;j++)CHECK(data[j]==0xce);
    vkDestroyFence(device,fence,NULL);
    vkFreeCommandBuffers(device,pool,1,&cmd);
    vkUnmapMemory(device,mem);
    vkDestroyBuffer(device,output,NULL);
    vkFreeMemory(device,mem,NULL);
    vkDestroyFramebuffer(device,framebuffer,NULL);
    vkDestroyRenderPass(device,pass,NULL);
    for(unsigned i=0;i<count;i++){
        VkImageSubresource2EXT sub={.sType=VK_STRUCTURE_TYPE_IMAGE_SUBRESOURCE_2_EXT,.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0}};
        VkImageCompressionPropertiesEXT props=poison();
        VkSubresourceLayout2EXT layout={.sType=VK_STRUCTURE_TYPE_SUBRESOURCE_LAYOUT_2_EXT,.pNext=&props};
        vkGetImageSubresourceLayout2EXT(device,image[i],&sub,&layout);
        uncompressed(props); ++layouts;
        vkDestroyImageView(device,view[i],NULL);
        vkDestroyImage(device,image[i],NULL);
        vkFreeMemory(device,imem[i],NULL);
    }
    ++checks_by_request[r]; ++cases; multisample_cases+=(count==2);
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
    ATTACHMENT_PROCS(LOAD_D)
    vkGetDeviceQueue(device,q,0,&queue);
    CHECK(queue);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    VK(vkCreateCommandPool(device,&pc,NULL,&pool));

    const VkFormat formats[2]={VK_FORMAT_R8G8B8A8_UNORM,VK_FORMAT_B8G8R8A8_UNORM};
    for(unsigned f=0;f<2;f++)for(unsigned s=0;s<2;s++)for(unsigned i=0;i<7;i++)
        clear_attachment(formats[f],s?VK_SAMPLE_COUNT_4_BIT:VK_SAMPLE_COUNT_1_BIT,i);
    for(unsigned i=0;i<7;i++)CHECK(checks_by_request[i]==4);
    CHECK(cases==28 && fences==28 && layouts==42 && multisample_cases==14 && checked_pixels==7084);
    vkDestroyCommandPool(device,pool,NULL);
    vkDestroyDevice(device,NULL);
    vkDestroyInstance(instance,NULL);
    printf("{\"passed\":true,\"interface\":\"%s\",\"requests\":7,\"attachmentCases\":%u,\"msaa4Resolves\":%u,"
           "\"checkedPixels\":%u,\"fences\":%u,\"layouts\":%u}\n",mode,cases,multisample_cases,checked_pixels,fences,layouts);
    return 0;
}
