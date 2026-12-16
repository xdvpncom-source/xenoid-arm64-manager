/* SPDX-License-Identifier: MIT */
#include <android/hardware_buffer.h>
#include <hardware/gralloc.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/stat.h>
#include <string.h>
int main(void) {
   void *hw=dlopen("libhardware.so",RTLD_NOW);
   void *nw=dlopen("libnativewindow.so",RTLD_NOW);
   int (*get_mod)(const char*, const hw_module_t**) = hw ? dlsym(hw,"hw_get_module") : NULL;
   const native_handle_t *(*get_handle)(const AHardwareBuffer*) = nw ? dlsym(nw,"AHardwareBuffer_getNativeHandle") : NULL;
   const gralloc_module_t *gr=NULL;
   if (!get_mod||!get_handle||get_mod("gralloc",(const hw_module_t**)&gr)||!gr||!gr->lock_ycbcr||!gr->unlock) {
     printf("modules %d %d %d\n",!!get_mod,!!get_handle,!!gr);
     return 1;
   }
   for (unsigned i=0;i<4;i++) {
      AHardwareBuffer_Desc d={.width=i%2?642:320,.height=i%2?362:192,.layers=1,
         .format=i<2?0x23:0x32315659, .usage=AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN|AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN|AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE};
      AHardwareBuffer *b=NULL;
      int r=AHardwareBuffer_allocate(&d,&b);
      if (r||!b) { printf("allocation %u: %d\n",i,r);continue; }
      const native_handle_t *h=get_handle(b);
      if (!h||h->numFds!=1) {puts("unexpected fds"); return 2;}
      struct stat st;
      if(fstat(h->data[0],&st))return 3;
      struct android_ycbcr v={0};
      r=gr->lock_ycbcr(gr,h,0,0,0,0,0,&v);
      if(r) printf("lock error %d\n",r);
      else {
         uintptr_t y=(uintptr_t)v.y,cb=(uintptr_t)v.cb,cr=(uintptr_t)v.cr;
         uint64_t base=0;
         if(h->numInts==13)memcpy(&base,h->data+5,8);
         printf("fmt=%x ints=%d size=%lld yzero=%d bounded=%d baseok=%d stride=%zu,%zu step=%zu cb=%zu cr=%zu metadata=%d\n",
            d.format,h->numInts,(long long)st.st_size,y==0,y<(size_t)st.st_size&&cb<(size_t)st.st_size&&cr<(size_t)st.st_size,
            y==base,v.ystride,v.cstride,v.chroma_step,cb-y<1000000?cb-y:0,cr-y<1000000?cr-y:0,
            h->numInts==13&&h->data[1]==0x3141592&&h->data[4]==0&&h->data[9]==(int)d.format&&h->data[10]==(int)d.width&&h->data[11]==(int)d.height);
         if(gr->unlock(gr,h))return 4;
      }
      AHardwareBuffer_release(b);
   }
   return 0;
}
