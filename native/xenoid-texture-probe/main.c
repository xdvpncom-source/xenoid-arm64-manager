/* Offscreen GLES 3 bilinear sampler check. Run each comparison in a fresh process. */
#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { TW = 31, TH = 23, W = 80, H = 64, FRAMES = 8, D = 2048, DX = 714, DY = 646 };
enum { X0 = 1025, Y0 = 1153, FX = 278, FY = 246 };
_Static_assert((W-1)*DX + X0 + (FRAMES-1)*FX < (TW-1)*D, "texture x range");
_Static_assert((H-1)*DY + Y0 + (FRAMES-1)*FY < (TH-1)*D, "texture y range");
_Static_assert(256u*D*D <= UINT32_MAX, "bilinear accumulator");

static uint8_t texels[TH][TW][4], pixels[H][W][4];
static const char vertex[] =
    "#version 300 es\n"
    "const vec2 pos[3] = vec2[3](vec2(-1,-1),vec2(3,-1),vec2(-1,3));\n"
    "void main() { gl_Position = vec4(pos[gl_VertexID],0.0,1.0); }\n";
static const char fragment[] =
    "#version 300 es\n"
    "precision highp float;\n"
    "precision highp int;\n"
    "uniform highp sampler2D sourceTex;\n"
    "uniform highp vec4 grid;\n"
    "layout(location=0) out highp vec4 color;\n"
    "void main() {\n"
    "  vec2 p = floor(gl_FragCoord.xy)*grid.xy + grid.zw;\n"
    "  color = texture(sourceTex, (p+vec2(0.5))/vec2(textureSize(sourceTex,0)));\n"
    "}\n";

static GLuint compile(GLenum type, const char *src)
{
    GLuint shader = glCreateShader(type);
    if (!shader) return 0;
    glShaderSource(shader, 1, &src, NULL);
    glCompileShader(shader);
    GLint ok = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (ok) return shader;
    glDeleteShader(shader);
    return 0;
}

/* Source coordinates are in units of 1/D texel from the first texel center.
 * The weights sum to D^2. Round only once, half up, after both axes. */
static unsigned reference(unsigned sx, unsigned sy, unsigned c)
{
    unsigned x = sx/D, y = sy/D, u = sx%D, v = sy%D;
    uint32_t a = texels[y][x][c]*(D-u) + texels[y][x+1][c]*u;
    uint32_t b = texels[y+1][x][c]*(D-u) + texels[y+1][x+1][c]*u;
    return (a*(D-v) + b*v + D*D/2)/(D*D);
}

static uint64_t hash_byte(uint64_t hash, unsigned value)
{
    return (hash ^ value) * UINT64_C(1099511628211);
}

int main(void)
{
    static const EGLint request[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE
    };
    static const EGLint size[] = { EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE };
    static const EGLint context[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLSurface surface = EGL_NO_SURFACE;
    EGLContext ctx = EGL_NO_CONTEXT;
    EGLConfig config = NULL;
    EGLint n = 0, egl_error = EGL_SUCCESS;
    GLenum gl_error = GL_NO_ERROR;
    GLint major = 0, linked = 0;
    GLuint vs = 0, fs = 0, program = 0, texture = 0, target = 0, fbo = 0, vao = 0;
    int initialized = 0, current = 0;
    const char *failure = NULL;
    uint64_t digest = UINT64_C(14695981039346656037), cpu_digest = digest;
    unsigned pixel_errors = 0, channel_errors = 0, over_one = 0;
    unsigned max_error = 0, sum_error = 0, sum_pixel_max = 0;
    const unsigned count = W*H*FRAMES;

#define REQUIRE(test, stage) do { if (!(test)) { failure = (stage); goto cleanup; } } while (0)
#define CHECK_GL(stage) REQUIRE((gl_error = glGetError()) == GL_NO_ERROR, (stage))
#define END_EGL(call, stage) do { if (!(call) && !failure) { failure = (stage); egl_error = eglGetError(); } } while (0)

    display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    REQUIRE(display != EGL_NO_DISPLAY, "display");
    REQUIRE(eglInitialize(display, NULL, NULL), "initialize");
    initialized = 1;
    REQUIRE(eglBindAPI(EGL_OPENGL_ES_API), "bind_api");
    REQUIRE(eglChooseConfig(display, request, &config, 1, &n) && n == 1, "config");
    surface = eglCreatePbufferSurface(display, config, size);
    REQUIRE(surface != EGL_NO_SURFACE, "pbuffer");
    ctx = eglCreateContext(display, config, EGL_NO_CONTEXT, context);
    REQUIRE(ctx != EGL_NO_CONTEXT, "context");
    REQUIRE(eglMakeCurrent(display, surface, surface, ctx), "make_current");
    current = 1;
    glGetIntegerv(GL_MAJOR_VERSION, &major);
    CHECK_GL("version");
    REQUIRE(major >= 3, "gles3_required");

    vs = compile(GL_VERTEX_SHADER, vertex);
    REQUIRE(vs, "vertex_shader");
    fs = compile(GL_FRAGMENT_SHADER, fragment);
    REQUIRE(fs, "fragment_shader");
    program = glCreateProgram();
    REQUIRE(program, "program");
    glAttachShader(program, vs);
    glAttachShader(program, fs);
    glLinkProgram(program);
    glGetProgramiv(program, GL_LINK_STATUS, &linked);
    REQUIRE(linked, "link");
    glUseProgram(program);
    GLint sampler = glGetUniformLocation(program, "sourceTex");
    GLint grid = glGetUniformLocation(program, "grid");
    REQUIRE(sampler >= 0 && grid >= 0, "uniforms");
    glUniform1i(sampler, 0);
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    CHECK_GL("pipeline");

    uint32_t rng = UINT32_C(0x315a5c37);
    for (unsigned y = 0; y < TH; ++y)
        for (unsigned x = 0; x < TW; ++x)
            for (unsigned c = 0; c < 4; ++c) {
                rng ^= rng << 13;
                rng ^= rng >> 17;
                rng ^= rng << 5;
                texels[y][x][c] = (uint8_t)(rng >> 24);
            }
    glActiveTexture(GL_TEXTURE0);
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAX_LEVEL, 0);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, TW, TH, 0, GL_RGBA, GL_UNSIGNED_BYTE, texels);
    CHECK_GL("texture");

    /* A single-sample, linear RGBA8 renderbuffer excludes window colorspace,
     * presentation and multisampling from the comparison. */
    glGenRenderbuffers(1, &target);
    glBindRenderbuffer(GL_RENDERBUFFER, target);
    glRenderbufferStorage(GL_RENDERBUFFER, GL_RGBA8, W, H);
    glGenFramebuffers(1, &fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, fbo);
    glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, target);
    REQUIRE(glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE, "framebuffer");
    glDisable(GL_DITHER);
    glDisable(GL_BLEND);
    glViewport(0, 0, W, H);
    CHECK_GL("target");

    for (unsigned f = 0; f < FRAMES; ++f) {
        const unsigned ox = X0 + f*FX, oy = Y0 + f*FY;
        glUniform4f(grid, (float)DX/D, (float)DY/D, (float)ox/D, (float)oy/D);
        glDrawArrays(GL_TRIANGLES, 0, 3);
        CHECK_GL("draw");
        glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
        CHECK_GL("readback");
        for (unsigned y = 0; y < H; ++y)
            for (unsigned x = 0; x < W; ++x) {
                unsigned peak = 0;
                for (unsigned c = 0; c < 4; ++c) {
                    const unsigned got = pixels[y][x][c];
                    const unsigned want = reference(x*DX+ox, y*DY+oy, c);
                    const unsigned delta = got > want ? got-want : want-got;
                    digest = hash_byte(digest, got);
                    cpu_digest = hash_byte(cpu_digest, want);
                    sum_error += delta;
                    channel_errors += delta != 0;
                    over_one += delta > 1;
                    if (delta > peak) peak = delta;
                }
                pixel_errors += peak != 0;
                sum_pixel_max += peak;
                if (peak > max_error) max_error = peak;
            }
    }

cleanup:
    if (failure) {
        egl_error = eglGetError();
        if (current && !gl_error) gl_error = glGetError();
    }
    if (current) {
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        glUseProgram(0);
        glDeleteFramebuffers(1, &fbo);
        glDeleteRenderbuffers(1, &target);
        glDeleteTextures(1, &texture);
        glDeleteVertexArrays(1, &vao);
        if (program) glDeleteProgram(program);
        if (vs) glDeleteShader(vs);
        if (fs) glDeleteShader(fs);
        if (!failure && (gl_error = glGetError()) != GL_NO_ERROR) failure = "gl_cleanup";
        END_EGL(eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT), "unbind");
    }
    if (ctx != EGL_NO_CONTEXT) END_EGL(eglDestroyContext(display, ctx), "destroy_context");
    if (surface != EGL_NO_SURFACE) END_EGL(eglDestroySurface(display, surface), "destroy_pbuffer");
    if (initialized) END_EGL(eglTerminate(display), "terminate");
    END_EGL(eglReleaseThread(), "release_thread");
    if (failure) {
        printf("{\"ok\":false,\"stage\":\"%s\",\"egl_error\":%d,\"gl_error\":%u}\n",
               failure, egl_error, gl_error);
        return EXIT_FAILURE;
    }
    printf("{\"ok\":true,\"texture\":[%d,%d],\"frame\":[%d,%d],\"frames\":%d,"
           "\"pixels\":%u,\"fnv1a64\":\"%016" PRIx64 "\",\"reference_fnv1a64\":\"%016" PRIx64 "\","
           "\"max_error\":%u,\"mean_pixel_max_error\":%.9f,\"pixels_with_error\":%u,"
           "\"mean_channel_error\":%.9f,\"channels_with_error\":%u,\"channels_over_1\":%u}\n",
           TW, TH, W, H, FRAMES, count, digest, cpu_digest, max_error,
           (double)sum_pixel_max/count, pixel_errors, (double)sum_error/(4*count),
           channel_errors, over_one);
    return EXIT_SUCCESS;
}
