/* SPDX-License-Identifier: MIT
 * Android API 33. Render only self-allocated, synthetic test frames.
 * Link directly against the Mesa EGL and GLES libraries. Define
 * XENOID_QA_INSTALLED to require vendor mappings in the installed trial.
 */
#include <android/hardware_buffer.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define CHECK(x) do { if (!(x)) { printf("failed %s at %d egl=%x gl=%x\n",#x,__LINE__,eglGetError(),glGetError()); exit(1); } } while (0)
static GLuint shader(GLenum type, const char *body) {
   GLint ok = 0;
   GLuint s=glCreateShader(type);
   glShaderSource(s,1,&body,NULL);
   glCompileShader(s);
   glGetShaderiv(s,GL_COMPILE_STATUS,&ok);
   CHECK(ok);
   return s;
}
static void check_mapping(const char *lib) {
#ifdef XENOID_QA_INSTALLED
   const char *dir="/vendor/lib64/";
#else
   char dir[512];
   CHECK(getcwd(dir,sizeof(dir)));
#endif
   FILE *fp=fopen("/proc/self/maps","r");
   CHECK(fp);
   int present=0;
   char line[1024];
   while(fgets(line,sizeof(line),fp)) {
      if(strstr(line,lib)) {
         CHECK(strstr(line,dir)!=NULL);
         present=1;
      }
   }
   fclose(fp);
   CHECK(present);
}
int main(void) {
   setbuf(stdout,NULL);
   check_mapping("libEGL_mesa.so");
   check_mapping("libgallium_dri.so");
   const EGLint request[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,
     EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};
   const EGLint size[]={EGL_WIDTH,64,EGL_HEIGHT,32,EGL_NONE};
   const EGLint context[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};
   EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);
   CHECK(d && eglInitialize(d,NULL,NULL));
   EGLConfig cfg=NULL;
   EGLint n=0;
   CHECK(eglChooseConfig(d,request,&cfg,1,&n)&&n);
   EGLSurface surface=eglCreatePbufferSurface(d,cfg,size);
   EGLContext ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,context);
   CHECK(ctx && surface && eglMakeCurrent(d,surface,surface,ctx));
   void *sys=dlopen("libEGL.so",RTLD_NOW|RTLD_LOCAL);
   PFNEGLGETNATIVECLIENTBUFFERANDROIDPROC native = sys? dlsym(sys,"eglGetNativeClientBufferANDROID"):NULL;
   if (!native&&sys) {
      __eglMustCastToProperFunctionPointerType (*get)(const char*)=dlsym(sys,"eglGetProcAddress");
      if(get)native=(PFNEGLGETNATIVECLIENTBUFFERANDROIDPROC)get("eglGetNativeClientBufferANDROID");
   }
   CHECK(native);
   PFNGLEGLIMAGETARGETTEXTURE2DOESPROC target=(PFNGLEGLIMAGETARGETTEXTURE2DOESPROC)eglGetProcAddress("glEGLImageTargetTexture2DOES");
   CHECK(target);
   GLuint vs=shader(GL_VERTEX_SHADER,"#version 300 es\nout vec2 uv;void main(){uv=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(uv*2.-1.,0.,1.);}");
   GLuint fs=shader(GL_FRAGMENT_SHADER,"#version 300 es\n#extension GL_OES_EGL_image_external_essl3 : require\nprecision highp float;in vec2 uv;uniform samplerExternalOES tex;out vec4 color;void main(){color=texture(tex,uv);}");
   GLuint p=glCreateProgram();glAttachShader(p,vs);glAttachShader(p,fs);glLinkProgram(p);
   GLint linked=0;glGetProgramiv(p,GL_LINK_STATUS,&linked);CHECK(linked);
   glUseProgram(p);glUniform1i(glGetUniformLocation(p,"tex"),0);
   glViewport(0,0,64,32);
   unsigned pixels=0,frames=0;
   for (unsigned i=0;i<4;i++) {
      AHardwareBuffer_Desc desc={.width=i%2?642:320,.height=i%2?362:192,.layers=1,
         .format=i<2?0x23:0x32315659, .usage=AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN|AHARDWAREBUFFER_USAGE_CPU_READ_OFTEN|AHARDWAREBUFFER_USAGE_GPU_SAMPLED_IMAGE};
      printf("%x %ux%u ",desc.format,desc.width,desc.height);
      for (unsigned k=0;k<256;k++) {
         AHardwareBuffer *b=NULL;
         CHECK(!AHardwareBuffer_allocate(&desc,&b)&&b);
         AHardwareBuffer_Planes v={0};
         CHECK(!AHardwareBuffer_lockPlanes(b,AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN,-1,NULL,&v));
         CHECK(v.planeCount==3);
         /* Limited-range BT.601 primary colors also catch swapped chroma. */
         static const unsigned char colors[][6] = {
            {16,128,128,0,0,0}, {235,128,128,255,255,255},
            {81,90,240,255,0,0}, {41,240,110,0,0,255},
         };
         const unsigned char *color=colors[k%4];
         for (int plane=0;plane<3;plane++) {
            AHardwareBuffer_Plane *q=v.planes+plane;
            for (unsigned row=0;row<(plane?desc.height/2:desc.height);row++) {
               unsigned char *ptr=(unsigned char*)q->data+row*q->rowStride;
               for(unsigned x=0;x<(plane?desc.width/2:desc.width);x++)ptr[x*q->pixelStride]=color[plane];
            }
         }
         CHECK(!AHardwareBuffer_unlock(b,NULL));
         EGLClientBuffer client=native(b);
         CHECK(client);
         EGLImage img=eglCreateImage(d,EGL_NO_CONTEXT,EGL_NATIVE_BUFFER_ANDROID,client,NULL);
         CHECK(img!=EGL_NO_IMAGE);
         GLuint tx=0;
         glGenTextures(1,&tx);
         glBindTexture(GL_TEXTURE_EXTERNAL_OES,tx);
         glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MIN_FILTER,GL_LINEAR);
         glTexParameteri(GL_TEXTURE_EXTERNAL_OES,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
         target(GL_TEXTURE_EXTERNAL_OES,img);
         CHECK(glGetError()==GL_NO_ERROR);
         glDrawArrays(GL_TRIANGLES,0,3);
         CHECK(eglDestroyImage(d,img));
         AHardwareBuffer_release(b);
         glDeleteTextures(1,&tx);
         unsigned char rgba[64*32*4];
         glReadPixels(0,0,64,32,GL_RGBA,GL_UNSIGNED_BYTE,rgba);
         CHECK(glGetError()==GL_NO_ERROR);
         for(unsigned j=0;j<sizeof(rgba);j+=4) {
            for(int c=0;c<3;c++) {
               if(abs((int)rgba[j+c]-color[c+3])>3) {
                  printf("color %u at %u: %u,%u,%u\n",k,j,rgba[j],rgba[j+1],rgba[j+2]);return 2;
               }
            }
            CHECK(rgba[j+3]==255);
            pixels++;
         }
         frames++;
      }
      printf("ok\n");
   }
   glDeleteProgram(p);glDeleteShader(vs);glDeleteShader(fs);
   CHECK(eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT));
   CHECK(eglDestroySurface(d,surface)&&eglDestroyContext(d,ctx)&&eglTerminate(d));
   printf("verified %u frames and %u pixels\n",frames,pixels);
   return 0;
}
