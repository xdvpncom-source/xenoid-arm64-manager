// SPDX-License-Identifier: MIT
// Public Vulkan, simultaneous default and explicit ASTC decode views with two image updates.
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

#include <math.h>
#include "astc_vectors.h"
#include "decode_mode_spv.h"

#define SAMPLE_PROCS(X) X(CreateImageView) X(DestroyImageView) X(CreateDescriptorSetLayout) X(DestroyDescriptorSetLayout) \
 X(CreateDescriptorPool) X(DestroyDescriptorPool) X(AllocateDescriptorSets) X(UpdateDescriptorSets) X(CreatePipelineLayout) \
 X(DestroyPipelineLayout) X(CreateSampler) X(DestroySampler) X(CreateShaderModule) X(DestroyShaderModule) \
 X(CreateComputePipelines) X(DestroyPipeline) X(CmdBindPipeline) X(CmdBindDescriptorSets) X(CmdPushConstants) X(CmdDispatch)
SAMPLE_PROCS(DECLARE)
static VkDescriptorSetLayout sl;
static VkDescriptorPool dp;
static VkDescriptorSet set;
static VkPipelineLayout pl;
static VkShaderModule module;
static VkPipeline pipeline;
static VkSampler sampler;
static unsigned fences,views,counts[2],hdr_count;

static void setup(void){
    VkDescriptorSetLayoutBinding bindings[4];
    for(unsigned i=0;i<4;i++)bindings[i]=(VkDescriptorSetLayoutBinding){
        i,i==3?VK_DESCRIPTOR_TYPE_STORAGE_BUFFER:VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,1,VK_SHADER_STAGE_COMPUTE_BIT,NULL};
    VkDescriptorSetLayoutCreateInfo sci={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,.bindingCount=4,.pBindings=bindings};
    VK(vkCreateDescriptorSetLayout(device,&sci,NULL,&sl));
    VkDescriptorPoolSize sizes[]={{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,3},{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1}};
    VkDescriptorPoolCreateInfo pci={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,.maxSets=1,.poolSizeCount=2,.pPoolSizes=sizes};
    VK(vkCreateDescriptorPool(device,&pci,NULL,&dp));
    VkDescriptorSetAllocateInfo alloc={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,.descriptorPool=dp,.descriptorSetCount=1,.pSetLayouts=&sl};
    VK(vkAllocateDescriptorSets(device,&alloc,&set));
    VkPushConstantRange push={VK_SHADER_STAGE_COMPUTE_BIT,0,16};
    VkPipelineLayoutCreateInfo pli={.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,.setLayoutCount=1,.pSetLayouts=&sl,
        .pushConstantRangeCount=1,.pPushConstantRanges=&push};
    VK(vkCreatePipelineLayout(device,&pli,NULL,&pl));
    VkShaderModuleCreateInfo sh={.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,.codeSize=sizeof(compute_code),.pCode=compute_code};
    VK(vkCreateShaderModule(device,&sh,NULL,&module));
    VkComputePipelineCreateInfo ci={.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,.layout=pl,.basePipelineIndex=-1,
        .stage={.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,.stage=VK_SHADER_STAGE_COMPUTE_BIT,.module=module,.pName="main"}};
    VK(vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&ci,NULL,&pipeline));
    VkSamplerCreateInfo si={.sType=VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO,.magFilter=VK_FILTER_LINEAR,.minFilter=VK_FILTER_LINEAR,
        .mipmapMode=VK_SAMPLER_MIPMAP_MODE_NEAREST,.maxAnisotropy=1,.addressModeU=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
        .addressModeV=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,.addressModeW=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE};
    VK(vkCreateSampler(device,&si,NULL,&sampler));
}
typedef struct { VkBuffer buf; VkDeviceMemory memory; void *data; } Storage;
static Storage storage(unsigned capacity,VkBufferUsageFlags usage){
    Storage result={0};
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=capacity,.usage=usage,.sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VK(vkCreateBuffer(device,&bi,NULL,&result.buf));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(device,result.buf,&req);
    CHECK(req.size>=capacity);
    result.memory=allocate(req);
    VK(vkBindBufferMemory(device,result.buf,result.memory,0));
    VK(vkMapMemory(device,result.memory,0,capacity,0,&result.data));
    CHECK(result.data);
    return result;
}
static void finish(Storage b){
    vkUnmapMemory(device,b.memory);
    vkDestroyBuffer(device,b.buf,NULL);
    vkFreeMemory(device,b.memory,NULL);
}
typedef struct { const uint8_t *blocks; const float *rgba; const float *unorm; float nearest,linear; } Vector;
static const Vector fixtures[]={
    {astc_data_0,astc_reference_0,byte_ref_0,1e-6f,2e-5f},
    {astc_data_1,astc_reference_1,byte_ref_1,1e-6f,2e-5f},
    {astc_data_2,astc_reference_2,NULL,2e-6f,2e-5f},
    {astc_data_3,astc_reference_3,NULL,2e-6f,2e-5f},
    {data0,expected0,NULL,0,.15104f},
    {data1,expected1,NULL,0,.128f},
    {data2,expected2,NULL,0,1.31008f}
};
// Shared exponent conversion uses the independent reference texel before filtering.
static double value(Vector v,unsigned pixel,unsigned channel,int shared,int explicit_mode,int srgb){
    const float *rgba=v.rgba+4*pixel;
    if(!explicit_mode || srgb)return rgba[channel];
    if(!shared){CHECK(v.unorm);return v.unorm[4*pixel+channel];}
    if(channel==3)return 1;
    float rgb[3],largest=0;
    for(unsigned i=0;i<3;i++){
        rgb[i]=fminf(65504.f,fmaxf(0.f,rgba[i]));
        largest=fmaxf(largest,rgb[i]);
    }
    int exponent=0;
    frexpf(largest,&exponent);
    float step=ldexpf(1,exponent-9<-24?-24:exponent-9);
    return truncf(rgb[channel]/step)*step;
}
static float expected(Vector v,unsigned x,unsigned y,unsigned w,unsigned h,unsigned ch,unsigned mode,int shared,int srgb,int constant){
#define AT(X,Y) value(v,constant?0:(Y)*w+(X),ch,shared,mode%3==2,srgb)
    if(mode<3)return (float)AT(x,y);
    unsigned x0=x?x-1:0,y1=y+1<h?y+1:y;
    return (float)((AT(x0,y)*.25+AT(x,y)*.75)*.75+(AT(x0,y1)*.25+AT(x,y1)*.75)*.25);
#undef AT
}
static void pair(unsigned index,unsigned kind,unsigned shared,unsigned phasepair){
    static const unsigned block[][2]={{4,4},{5,4},{5,5},{6,5},{6,6},{8,5},{8,6},{8,8},{10,5},{10,6},{10,8},{10,10},{12,10},{12,12}};
    CHECK(index<14 && kind<=2 && shared<=1 && phasepair<=2);
    int constant=index!=0;
    unsigned w=constant?block[index][0]:13,h=constant?block[index][1]:9;
    unsigned pixels=w*h,bytes=constant?16:192;
    VkFormat format=(VkFormat)(kind==2?VK_FORMAT_ASTC_4x4_SFLOAT_BLOCK_EXT+index:VK_FORMAT_ASTC_4x4_UNORM_BLOCK+index*2+kind);
    Vector vec[2];
    for(unsigned phase=0;phase<2;phase++){
        unsigned slot=phasepair?3+phasepair+phase:(kind==1?2:0)+phase;
        if(constant)slot=phasepair?6:kind==1?3:1;
        CHECK(slot<7);
        vec[phase]=fixtures[slot];
        if(constant && phase){
            vec[phase].blocks+=16;
            vec[phase].rgba+=16;
            if(vec[phase].unorm)vec[phase].unorm+=16;
        }
    }
    VkFormatProperties props;
    vkGetPhysicalDeviceFormatProperties(physical,format,&props);
    VkFormatFeatureFlags needed=VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT|VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_LINEAR_BIT;
    CHECK((props.optimalTilingFeatures&needed)==needed);
    VkPhysicalDeviceImageFormatInfo2 qi={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2,.type=VK_IMAGE_TYPE_2D,
        .format=format,.tiling=VK_IMAGE_TILING_OPTIMAL,.usage=VK_IMAGE_USAGE_TRANSFER_DST_BIT|VK_IMAGE_USAGE_SAMPLED_BIT};
    VkImageFormatProperties2 image_props={.sType=VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2};
    VK(vkGetPhysicalDeviceImageFormatProperties2(physical,&qi,&image_props));
    CHECK(image_props.imageFormatProperties.maxExtent.width>=w && image_props.imageFormatProperties.maxExtent.height>=h);
    VkImageCreateInfo ci={.sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,.imageType=qi.type,.format=format,.extent={w,h,1},
        .mipLevels=1,.arrayLayers=1,.samples=VK_SAMPLE_COUNT_1_BIT,.tiling=qi.tiling,.usage=qi.usage,
        .sharingMode=VK_SHARING_MODE_EXCLUSIVE,.initialLayout=VK_IMAGE_LAYOUT_UNDEFINED};
    VkImage image;
    VK(vkCreateImage(device,&ci,NULL,&image));
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(device,image,&req);
    VkDeviceMemory imem=allocate(req);
    VK(vkBindImageMemory(device,image,imem,0));
    VkImageView view[3];
    VkDescriptorImageInfo images[3];
    VkWriteDescriptorSet writes[4];
    for(unsigned i=0;i<3;i++){
        VkImageViewASTCDecodeModeEXT decode={.sType=VK_STRUCTURE_TYPE_IMAGE_VIEW_ASTC_DECODE_MODE_EXT,
            .decodeMode=i==2?(shared?VK_FORMAT_E5B9G9R9_UFLOAT_PACK32:VK_FORMAT_R8G8B8A8_UNORM):VK_FORMAT_R16G16B16A16_SFLOAT};
        VkImageViewCreateInfo vi={.sType=VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,.pNext=i?&decode:NULL,
            .image=image,.viewType=VK_IMAGE_VIEW_TYPE_2D,.format=format,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        VK(vkCreateImageView(device,&vi,NULL,&view[i]));views++;
        images[i]=(VkDescriptorImageInfo){sampler,view[i],VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        writes[i]=(VkWriteDescriptorSet){.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,.dstSet=set,.dstBinding=i,
            .descriptorCount=1,.descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,.pImageInfo=&images[i]};
    }
    const unsigned outputs=12*pixels*4*sizeof(float);
    Storage input=storage(2*bytes,VK_BUFFER_USAGE_TRANSFER_SRC_BIT);
    Storage output=storage(outputs,VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
    memcpy(input.data,vec[0].blocks,bytes);
    memcpy((uint8_t*)input.data+bytes,vec[1].blocks,bytes);
    memset(output.data,0xff,outputs);
    VkDescriptorBufferInfo bi={output.buf,0,outputs};
    writes[3]=(VkWriteDescriptorSet){.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,.dstSet=set,.dstBinding=3,
        .descriptorCount=1,.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.pBufferInfo=&bi};
    vkUpdateDescriptorSets(device,4,writes,0,NULL);
    VkCommandBufferAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,
                                    .level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(device,&ai,&cmd));
    VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&begin));
    vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline);
    vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pl,0,1,&set,0,NULL);
    for(unsigned phase=0;phase<2;phase++){
        VkImageMemoryBarrier bar={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
            .srcAccessMask=phase?VK_ACCESS_SHADER_READ_BIT:0,.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
            .oldLayout=phase?VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL:VK_IMAGE_LAYOUT_UNDEFINED,
            .newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,.image=image,.srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
            .dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        vkCmdPipelineBarrier(cmd,phase?VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT:VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&bar);
        VkBufferImageCopy copy={.bufferOffset=phase*bytes,.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1},.imageExtent={w,h,1}};
        vkCmdCopyBufferToImage(cmd,input.buf,image,VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,1,&copy);
        bar.oldLayout=bar.newLayout;bar.newLayout=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        bar.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;bar.dstAccessMask=VK_ACCESS_SHADER_READ_BIT;
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,0,0,NULL,0,NULL,1,&bar);
        for(unsigned mode=0;mode<6;mode++){
            uint32_t params[]={w,h,mode,phase};
            vkCmdPushConstants(cmd,pl,VK_SHADER_STAGE_COMPUTE_BIT,0,16,params);
            vkCmdDispatch(cmd,(w+7)/8,(h+7)/8,1);
        }
    }
    VkMemoryBarrier host={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&host,0,NULL,0,NULL);
    VK(vkEndCommandBuffer(cmd));
    VkFence fence;
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VK(vkCreateFence(device,&fi,NULL,&fence));
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(queue,1,&si,fence));
    VK(vkWaitForFences(device,1,&fence,VK_TRUE,20000000000ull)); ++fences;
    const float *values=output.data;
    for(unsigned phase=0;phase<2;phase++)for(unsigned mode=0;mode<6;mode++){
        float tolerance=mode>=3?vec[phase].linear:
            (!shared && mode==2 && kind!=1?0.f:vec[phase].nearest);
        for(unsigned y=0;y<h;y++)for(unsigned x=0;x<w;x++){
            for(unsigned c=0;c<4;c++){
                float ref=expected(vec[phase],x,y,w,h,c,mode,shared,kind==1,constant);
                float actual=values[((phase*6+mode)*pixels+y*w+x)*4+c];
                if(!isfinite(actual)||!isfinite(ref)||fabsf(ref-actual)>tolerance){
                    fprintf(stderr,"mismatch at footprint=%u kind=%u phase=%u mode=%u shared=%u x=%u y=%u channel=%u\n",
                        index,kind,phase,mode,shared,x,y,c);
                    exit(1);
                }
            }
            counts[shared]++;
            if(phasepair)hdr_count++;
        }
    }
    vkDestroyFence(device,fence,NULL);
    vkFreeCommandBuffers(device,pool,1,&cmd);
    for(unsigned i=0;i<3;i++)vkDestroyImageView(device,view[i],NULL);
    vkDestroyImage(device,image,NULL);
    vkFreeMemory(device,imem,NULL);
    finish(input);
    finish(output);
}
int main(int argc,char **argv){
    (void)argv;
    if(argc!=1) return 64;
    alarm(180);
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

    const char *names[]={VK_EXT_ASTC_DECODE_MODE_EXTENSION_NAME,VK_EXT_TEXTURE_COMPRESSION_ASTC_HDR_EXTENSION_NAME};
    unsigned match=0;
    for(uint32_t i=0;i<n;++i){
        if(!strcmp(extensions[i].extensionName,names[0]))match|=1;
        if(!strcmp(extensions[i].extensionName,names[1]))match|=2;
    }
    free(extensions);
    CHECK(match==3);
    VkPhysicalDeviceTextureCompressionASTCHDRFeaturesEXT hdr={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_TEXTURE_COMPRESSION_ASTC_HDR_FEATURES_EXT};
    VkPhysicalDeviceASTCDecodeFeaturesEXT features={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ASTC_DECODE_FEATURES_EXT,.pNext=&hdr};
    VkPhysicalDeviceFeatures2 caps={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&features};
    vkGetPhysicalDeviceFeatures2(physical,&caps);
    CHECK(features.decodeModeSharedExponent && hdr.textureCompressionASTC_HDR && caps.features.textureCompressionASTC_LDR);
    VkPhysicalDeviceFeatures basic={.textureCompressionASTC_LDR=VK_TRUE};
    vkGetPhysicalDeviceMemoryProperties(physical,&mem);
    uint32_t nq=0;
    vkGetPhysicalDeviceQueueFamilyProperties(physical,&nq,NULL);
    CHECK(nq>0 && nq<128);
    VkQueueFamilyProperties family[128];
    vkGetPhysicalDeviceQueueFamilyProperties(physical,&nq,family);
    unsigned q=0;
    for(;q<nq;q++)if(family[q].queueCount>0 && (family[q].queueFlags & VK_QUEUE_COMPUTE_BIT))break;
    CHECK(q<nq);
    float priority=1.0f;
    VkDeviceQueueCreateInfo qci={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueFamilyIndex=q,.queueCount=1,.pQueuePriorities=&priority};
    VkDeviceCreateInfo dc={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.pNext=&features,.pEnabledFeatures=&basic,.queueCreateInfoCount=1,.pQueueCreateInfos=&qci,
         .enabledExtensionCount=2,.ppEnabledExtensionNames=names};
    VK(vkCreateDevice(physical,&dc,NULL,&device));
#define LOAD_D(n) vk##n=(PFN_vk##n)vkGetDeviceProcAddr(device,"vk"#n); CHECK(vk##n);
    DEVICE_PROCS(LOAD_D)
    SAMPLE_PROCS(LOAD_D)
    vkGetDeviceQueue(device,q,0,&queue);
    CHECK(queue);
    VkCommandPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=q};
    VK(vkCreateCommandPool(device,&pc,NULL,&pool));

    setup();
    for(unsigned i=0;i<14;i++){
        for(unsigned kind=0;kind<3;kind++){
            pair(i,kind,0,0);
            pair(i,kind,1,0);
        }
        pair(i,2,1,1);
        if(!i)pair(i,2,1,2);
    }
    CHECK(views==297 && fences==99 && counts[0] && counts[1] && hdr_count);
    vkDestroySampler(device,sampler,NULL);
    vkDestroyPipeline(device,pipeline,NULL);
    vkDestroyShaderModule(device,module,NULL);
    vkDestroyPipelineLayout(device,pl,NULL);
    vkDestroyDescriptorPool(device,dp,NULL);
    vkDestroyDescriptorSetLayout(device,sl,NULL);
    vkDestroyCommandPool(device,pool,NULL);
    vkDestroyDevice(device,NULL);
    vkDestroyInstance(instance,NULL);
    printf("{\"passed\":true,\"interface\":\"framework-loader\",\"formats\":42,\"perViewPixels\":%u,"
           "\"rgb9e5SuitePixels\":%u,\"hdrPixels\":%u,\"views\":%u,\"fences\":%u}\n",
           counts[0],counts[1],hdr_count,views,fences);
    return 0;
}
