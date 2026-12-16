/* SPDX-License-Identifier: MIT
 * Directly exercise a staged Vulkan ICD without changing the system loader. */
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include <dlfcn.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) {printf("failed %s at %d\n",#x,__LINE__);return 1;} } while (0)
#define LOAD(name) PFN_vk##name name = (PFN_vk##name)get(instance,"vk"#name);CHECK(name)
int main(void) {
    void *lib=dlopen("./vulkan.lvp.so",RTLD_NOW|RTLD_LOCAL);
    CHECK(lib);
    PFN_vkGetInstanceProcAddr get=(PFN_vkGetInstanceProcAddr)dlsym(lib,"vk_icdGetInstanceProcAddr");
    CHECK(get);
    VkInstance instance=VK_NULL_HANDLE;
    LOAD(CreateInstance);
    VkApplicationInfo app={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.pApplicationName="xenoid-qa",.apiVersion=VK_API_VERSION_1_1};
    VkInstanceCreateInfo info={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&app};
    CHECK(CreateInstance(&info,NULL,&instance)==VK_SUCCESS);
    LOAD(EnumeratePhysicalDevices);
    LOAD(GetPhysicalDeviceProperties);
    LOAD(GetPhysicalDeviceQueueFamilyProperties);
    LOAD(CreateDevice);
    LOAD(DestroyDevice);
    LOAD(DeviceWaitIdle);
    LOAD(DestroyInstance);
    uint32_t count=1;
    VkPhysicalDevice gpu=VK_NULL_HANDLE;
    CHECK(EnumeratePhysicalDevices(instance,&count,&gpu)==VK_SUCCESS && count==1);
    VkPhysicalDeviceProperties props={0};
    GetPhysicalDeviceProperties(gpu,&props);
    CHECK(props.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU);
    VkQueueFamilyProperties qp={0};
    GetPhysicalDeviceQueueFamilyProperties(gpu,&count,&qp);
    CHECK(count==1 && qp.queueCount && (qp.queueFlags&VK_QUEUE_GRAPHICS_BIT));
    float priority=1.0f;
    VkDeviceQueueCreateInfo q={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueCount=1,.pQueuePriorities=&priority};
    VkDeviceCreateInfo cfg={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.queueCreateInfoCount=1,.pQueueCreateInfos=&q};
    VkDevice device=VK_NULL_HANDLE;
    CHECK(CreateDevice(gpu,&cfg,NULL,&device)==VK_SUCCESS);
    CHECK(DeviceWaitIdle(device)==VK_SUCCESS);
    DestroyDevice(device,NULL);
    DestroyInstance(instance,NULL);
    puts("CPU ICD instance, physical device, graphics queue and logical device ok");
    return 0;
}
