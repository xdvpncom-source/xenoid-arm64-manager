// SPDX-License-Identifier: MIT
// Ten subpass controls with both core renderpass2 and KHR entry points.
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
 X(DestroyDevice) X(GetDeviceQueue) X(CreateImage) X(DestroyImage) \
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


#define SUBPASS_PROCS(X) X(CreateImageView) X(DestroyImageView) X(CreateFramebuffer) X(DestroyFramebuffer) X(DestroyRenderPass) X(CmdClearAttachments)
SUBPASS_PROCS(DECLARE)
static unsigned cases,fences,checked_pixels,statuses;
typedef struct { unsigned count; int pass,sub; VkBool32 disallow; } Job;
static const Job jobs[10]={
    {1,-1,-1,0},{1,1,-1,0},{1,-1,0,1},{3,-1,-1,0},{3,0,-1,0},
    {3,-1,1,0},{3,1,-1,0},{3,-1,0,1},{3,-1,1,1},{3,1,1,1}
};
typedef struct {
    PFN_vkCreateRenderPass2 create;
    PFN_vkCmdBeginRenderPass2 begin;
    PFN_vkCmdNextSubpass2 next;
    PFN_vkCmdEndRenderPass2 end;
} Api;
static void run(const Api *api, unsigned n){
    enum { W=16,H=16,LENGTH=W*H*4,CAPACITY=2048 };
    const Job job=jobs[n];
    const unsigned count=1;
    VkFormat format=VK_FORMAT_R8G8B8A8_UNORM;
    VkImage image[1];
    VkDeviceMemory imem[1];
    VkImageView view[1];
    {
        unsigned i=0;
        VkSampleCountFlagBits ns=VK_SAMPLE_COUNT_1_BIT;
        VkImageType type=VK_IMAGE_TYPE_2D;
        VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.imageType=type,.format=format,
           .extent={W,H,1},.mipLevels=1,.arrayLayers=1,.samples=ns,.tiling=VK_IMAGE_TILING_OPTIMAL,.usage=VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
           .sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
        VK(vkCreateImage(device,&ci,NULL,&image[i]));
        VkMemoryRequirements req;
        vkGetImageMemoryRequirements(device,image[i],&req);
        imem[i]=allocate(req);
        VK(vkBindImageMemory(device,image[i],imem[i],0));
        VkImageViewCreateInfo vi={.sType=VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,.image=image[i],.viewType=VK_IMAGE_VIEW_TYPE_2D,
                                  .format=format,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        VK(vkCreateImageView(device,&vi,NULL,&view[i]));

    }
    VkAttachmentDescription2 desc={.sType=VK_STRUCTURE_TYPE_ATTACHMENT_DESCRIPTION_2,.format=format,
        .samples=VK_SAMPLE_COUNT_1_BIT,.loadOp=VK_ATTACHMENT_LOAD_OP_CLEAR,.storeOp=VK_ATTACHMENT_STORE_OP_STORE,
        .stencilLoadOp=VK_ATTACHMENT_LOAD_OP_DONT_CARE,.stencilStoreOp=VK_ATTACHMENT_STORE_OP_DONT_CARE,
        .initialLayout=VK_IMAGE_LAYOUT_UNDEFINED,.finalLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL};
    VkAttachmentReference2 ref={.sType=VK_STRUCTURE_TYPE_ATTACHMENT_REFERENCE_2,.attachment=0,
        .layout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,.aspectMask=VK_IMAGE_ASPECT_COLOR_BIT};
    VkRenderPassSubpassFeedbackInfoEXT status[3];
    memset(status,0xa5,sizeof(status));
    VkRenderPassSubpassFeedbackCreateInfoEXT fb[3];
    VkRenderPassCreationControlEXT ctl[3];
    VkSubpassDescription2 subpasses[3];
    for(unsigned i=0;i<job.count;i++){
        fb[i]=(VkRenderPassSubpassFeedbackCreateInfoEXT){.sType=VK_STRUCTURE_TYPE_RENDER_PASS_SUBPASS_FEEDBACK_CREATE_INFO_EXT,
            .pSubpassFeedback=&status[i]};
        ctl[i]=(VkRenderPassCreationControlEXT){.sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATION_CONTROL_EXT,.disallowMerging=job.disallow};
        subpasses[i]=(VkSubpassDescription2){.sType=VK_STRUCTURE_TYPE_SUBPASS_DESCRIPTION_2,.pNext=&fb[i],
            .pipelineBindPoint=VK_PIPELINE_BIND_POINT_GRAPHICS,.colorAttachmentCount=1,.pColorAttachments=&ref};
        if(job.sub==(int)i){
            if(n&1){ctl[i].pNext=&fb[i];subpasses[i].pNext=&ctl[i];}
            else fb[i].pNext=&ctl[i];
        }
    }
    VkSubpassDependency2 deps[4];
    for(unsigned i=0;i<=job.count;i++){
        deps[i]=(VkSubpassDependency2){.sType=VK_STRUCTURE_TYPE_SUBPASS_DEPENDENCY_2,
            .srcSubpass=i?i-1:VK_SUBPASS_EXTERNAL,.dstSubpass=i==job.count?VK_SUBPASS_EXTERNAL:i,
            .srcStageMask=i?VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT:VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
            .dstStageMask=i==job.count?VK_PIPELINE_STAGE_TRANSFER_BIT:VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
            .srcAccessMask=i?VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT:0,
            .dstAccessMask=i==job.count?VK_ACCESS_TRANSFER_READ_BIT:
                (VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT|(i?VK_ACCESS_COLOR_ATTACHMENT_READ_BIT:0)),
            .dependencyFlags=i&&i<job.count?VK_DEPENDENCY_BY_REGION_BIT:0};
    }
    VkRenderPassCreationFeedbackInfoEXT result={.postMergeSubpassCount=UINT32_MAX};
    VkRenderPassCreationFeedbackCreateInfoEXT feedback={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATION_FEEDBACK_CREATE_INFO_EXT,
        .pRenderPassFeedback=&result};
    VkRenderPassCreationControlEXT control={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATION_CONTROL_EXT,.disallowMerging=job.pass==1};
    VkRenderPassCreateInfo2 ci={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO_2,.attachmentCount=1,.pAttachments=&desc,
        .subpassCount=job.count,.pSubpasses=subpasses,.dependencyCount=job.count+1,.pDependencies=deps,.pNext=&feedback};
    if(job.pass>=0){
        if(n&1)feedback.pNext=&control;
        else {control.pNext=&feedback;ci.pNext=&control;}
    }
    VkRenderPass pass;
    VK(api->create(device,&ci,NULL,&pass));
    CHECK(result.postMergeSubpassCount==job.count);
    for(unsigned i=0;i<job.count;i++){
        int disabled=job.pass==1 || (job.sub==(int)i && job.disallow);
        VkSubpassMergeStatusEXT expected=disabled?VK_SUBPASS_MERGE_STATUS_DISALLOWED_EXT:
            job.count==1?VK_SUBPASS_MERGE_STATUS_NOT_MERGED_SINGLE_SUBPASS_EXT:VK_SUBPASS_MERGE_STATUS_NOT_MERGED_UNSPECIFIED_EXT;
        CHECK(status[i].subpassMergeStatus==expected && status[i].postMergeIndex==i);
        CHECK(status[i].description[0] && memchr(status[i].description,0,sizeof(status[i].description)));
        for(unsigned j=0;status[i].description[j];j++)CHECK((unsigned char)status[i].description[j]<128);
        statuses++;
    }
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
    VkClearValue red={0};
    VkRenderPassBeginInfo render={.sType=VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,.renderPass=pass,.framebuffer=framebuffer,
               .renderArea={{0,0},{W,H}},.clearValueCount=1,.pClearValues=&red};

    VkSubpassBeginInfo sb={.sType=VK_STRUCTURE_TYPE_SUBPASS_BEGIN_INFO,.contents=VK_SUBPASS_CONTENTS_INLINE};
    VkSubpassEndInfo se={.sType=VK_STRUCTURE_TYPE_SUBPASS_END_INFO};
    api->begin(cmd,&render,&sb);
    for(unsigned i=0;i<job.count;i++){
        VkClearAttachment color={.aspectMask=VK_IMAGE_ASPECT_COLOR_BIT};
        color.clearValue.color.float32[i]=1;
        color.clearValue.color.float32[3]=1;
        unsigned left=i*W/job.count, right=(i+1)*W/job.count;
        VkClearRect rect[2]={{{{(int)left,0},{W-left,H/2}},0,1},{{{(int)left,H/2},{right-left,H/2}},0,1}};
        vkCmdClearAttachments(cmd,1,&color,2,rect);
        if(i+1<job.count)api->next(cmd,&sb,&se);
    }
    api->end(cmd,&se);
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

        const unsigned char expected[][4]={{255,0,0,255},{0,255,0,255},{0,0,255,255}};
        unsigned owner=job.count==1||x<5?0:x<10?1:2;
        CHECK(!memcmp(data+4*(y*W+x),expected[owner],4));++checked_pixels;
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
        vkDestroyImageView(device,view[i],NULL);
        vkDestroyImage(device,image[i],NULL);
        vkFreeMemory(device,imem[i],NULL);
    }
    cases++;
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

    const char *names[]={VK_EXT_SUBPASS_MERGE_FEEDBACK_EXTENSION_NAME,VK_KHR_CREATE_RENDERPASS_2_EXTENSION_NAME};
    unsigned match=0;
    for(uint32_t i=0;i<n;++i){
        if(!strcmp(extensions[i].extensionName,names[0])&&extensions[i].specVersion>=2)match|=1;
        if(!strcmp(extensions[i].extensionName,names[1]))match|=2;
    }
    free(extensions);
    CHECK(match==3 && pd.apiVersion>=VK_API_VERSION_1_2);
    VkPhysicalDeviceSubpassMergeFeedbackFeaturesEXT features={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBPASS_MERGE_FEEDBACK_FEATURES_EXT};
    VkPhysicalDeviceFeatures2 available={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&features};
    vkGetPhysicalDeviceFeatures2(physical,&available);
    CHECK(features.subpassMergeFeedback==VK_TRUE);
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
         .enabledExtensionCount=2,.ppEnabledExtensionNames=names};
    VK(vkCreateDevice(physical,&dc,NULL,&device));
#define LOAD_D(n) vk##n=(PFN_vk##n)vkGetDeviceProcAddr(device,"vk"#n); CHECK(vk##n);
    DEVICE_PROCS(LOAD_D)
    SUBPASS_PROCS(LOAD_D)
    vkGetDeviceQueue(device,q,0,&queue);
    CHECK(queue);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    VK(vkCreateCommandPool(device,&pc,NULL,&pool));

    for(unsigned k=0;k<2;k++){
#define ENTRY(n) (PFN_vk##n)vkGetDeviceProcAddr(device,k?"vk"#n"KHR":"vk"#n)
        const Api api={ENTRY(CreateRenderPass2),ENTRY(CmdBeginRenderPass2),ENTRY(CmdNextSubpass2),ENTRY(CmdEndRenderPass2)};
        CHECK(api.create&&api.begin&&api.next&&api.end);
        for(unsigned i=0;i<10;i++)run(&api,i);
    }
    CHECK(checked_pixels==5120 && statuses==48 && fences==20 && cases==20);
    vkDestroyCommandPool(device,pool,NULL);
    vkDestroyDevice(device,NULL);
    vkDestroyInstance(instance,NULL);
    printf("{\"passed\":true,\"interface\":\"framework-loader\",\"paths\":2,\"cases\":%u,\"statusChecks\":%u,"
           "\"checkedPixels\":%u,\"fences\":%u}\n",cases,statuses,checked_pixels,fences);
    return 0;
}
