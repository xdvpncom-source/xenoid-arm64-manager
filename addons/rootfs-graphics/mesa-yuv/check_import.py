"""Compile and run the patched Mesa import checks on a 64-bit host."""

from pathlib import Path
import subprocess
import sys
import tempfile


def extract(tree):
    gr = (tree / "src/util/u_gralloc/u_gralloc_fallback.c").read_text()
    lp = (tree / "src/gallium/drivers/llvmpipe/lp_texture.c").read_text()
    gr = gr[gr.index("static unsigned\nget_native_buffer_fds("):
            gr.index("static int\nfallback_gralloc_get_yuv_info(")]
    if "xenoid_yuv_offsets(" not in gr:
        raise ValueError
    lp = lp[lp.index("\nllvmpipe_resource_from_handle("):]
    samples = lp[lp.index("if (template->nr_samples"):lp.index("return NULL;")]
    blocks = lp[lp.index("unsigned nblocksy ="):].split(";", 1)[0]
    extent = lp[lp.index("const uint64_t rows ="):lp.index("_screen->free_memory_fd(")]
    return (HARNESS.replace("@GRALLOC@", gr).replace("@SAMPLES@", samples)
            .replace("@BLOCKS@", blocks).replace("@EXTENT@", extent))


HARNESS = r"""
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { HAL_PIXEL_FORMAT_YV12 = 0x32315659, HAL_PIXEL_FORMAT_YCbCr_420_888 = 35,
       HAL_PIXEL_FORMAT_IMPLEMENTATION_DEFINED = 34 };
typedef struct { int version, numFds, numInts, data[]; } native_handle_t;
struct u_gralloc_buffer_handle { const native_handle_t *handle; int hal_format, pixel_stride; };
struct android_ycbcr { void *y, *cb, *cr; size_t ystride, cstride, chroma_step; };
@GRALLOC@

/* R8, RG8 and RGBA8 each store one pixel per block. Substitute only the
 * format lookups and success/failure exits around the driver's checks. */
#define util_format_get_nblocksx(fmt, x) (x)
#define util_format_get_nblocksy(fmt, y) (y)
#define util_format_get_blocksize(fmt) (fmt)
#define LP_RASTER_BLOCK_SIZE 4u
#define align(n, a) (((n) + (a) - 1) & ~((a) - 1))
struct plane { unsigned format, width0, height0, nr_samples, nr_storage_samples, last_level; };
struct handle { unsigned stride, offset; };
static bool fits(const struct plane *template, const struct handle *whandle, uint64_t size)
{
    @SAMPLES@ return false;
    @BLOCKS@;
    @EXTENT@ return false; }
    return true;
}

static int checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
    fprintf(stderr, "Failed at line %d, %s\n", __LINE__, #expr); exit(1); \
} } while (0)

static void layout(bool planar, bool cpu)
{
    /* 34 x 5 with 48-byte pitch, six luma rows and three chroma rows. */
    const uintptr_t base = UINT64_C(0x123456780000), origin = cpu ? base : 0;
    const unsigned cb = planar ? 384 : 288, cr = planar ? 288 : 289;
    const int format = planar ? HAL_PIXEL_FORMAT_YV12 : HAL_PIXEL_FORMAT_YCbCr_420_888;
    const int pitch = planar ? 32 : 48, size = planar ? 480 : 432;
    native_handle_t *h = calloc(1, sizeof(*h) + 14 * sizeof(int));
    CHECK(h);
    h->version = sizeof(*h); h->numFds = 1; h->numInts = 13;
    const int data[] = {41, 0x03141592, 0, size, 0, 0, 0, 0, 0, format, 34, 5, 48, pitch};
    memcpy(h->data, data, sizeof(data));
    memcpy(h->data + 5, &base, sizeof(base));
    struct u_gralloc_buffer_handle desc = {h, format, 48};
    struct android_ycbcr v = {(void *)origin, (void *)(origin + cb), (void *)(origin + cr),
                              48, pitch, planar ? 1u : 2u};
    int fds[3];
    CHECK(get_native_buffer_fds(h, fds) == 1 && fds[0] == 41);
    CHECK(xenoid_yuv_offsets(&desc, &v) == 0);
    CHECK(!v.y && (uintptr_t)v.cb == cb && (uintptr_t)v.cr == cr);
    desc.hal_format = HAL_PIXEL_FORMAT_IMPLEMENTATION_DEFINED;
    CHECK(xenoid_yuv_offsets(&desc, &v) == 0);
    CHECK(fits(&(struct plane){1,34,5,0,0,0}, &(struct handle){48,0}, size));
    CHECK(fits(&(struct plane){planar ? 1u : 2u,17,3,1,1,0}, &(struct handle){pitch,cb}, size));
    if (planar)
        CHECK(fits(&(struct plane){1,17,3,1,1,0}, &(struct handle){pitch,cr}, size));

#define REJECT(field, bad) do { int saved = field; field = bad; \
    CHECK(xenoid_yuv_offsets(&desc, &v) == -EINVAL); field = saved; \
} while (0)
    REJECT(h->numFds, 2); REJECT(h->numInts, 12); REJECT(h->data[1], 0);
    REJECT(h->data[3], size - 1); REJECT(h->data[9], 0); REJECT(desc.hal_format, 1);
    REJECT(h->data[10], 0); REJECT(h->data[11], -1); REJECT(h->data[10], INT_MAX);
    REJECT(h->data[12], 34); REJECT(h->data[13], pitch - 1);
    REJECT(v.chroma_step, 0); REJECT(v.ystride, 34); REJECT(v.cstride, 0);
    v.cb = v.cr;
    CHECK(xenoid_yuv_offsets(&desc, &v) == -EINVAL);
    v.y = (void *)(base + 1);
    v.cb = (void *)(base + 1 + cb);
    v.cr = (void *)(base + 1 + cr);
    CHECK(xenoid_yuv_offsets(&desc, &v) == -EINVAL);
    v.y = NULL;
    v.cb = (void *)(uintptr_t)cb;
    v.cr = (void *)(uintptr_t)cr;
    memset(h->data + 5, 0xff, sizeof(base));
    CHECK(xenoid_yuv_offsets(&desc, &v) == -EINVAL);
    h->numFds = 4;
    CHECK(!get_native_buffer_fds(h, fds));
    free(h);
}

int main(void)
{
    _Static_assert(sizeof(uintptr_t) == 8, "LP64 host required");
    for (int i = 0; i < 4; ++i) layout(i & 1, i & 2);
    /* Last row ends at 288 + 2 * 48 + 34, without trailing padding. */
    struct plane p = {2,17,3,1,1,0};
    struct handle h = {48,288};
    CHECK(fits(&p,&h,418));
    CHECK(!fits(&p,&h,417));
    CHECK(!fits(&p,&h,287));
    CHECK(!fits(&p,&(struct handle){33,0},418));
    CHECK(!fits(&p,&(struct handle){1u << 30,0},UINT64_MAX));
    CHECK(!fits(&(struct plane){1,0,3,0,0,0},&h,418));
    CHECK(!fits(&(struct plane){1,17,0,0,0,0},&h,418));
    CHECK(!fits(&(struct plane){4,17,3,0,0,0},&h,1024));
    CHECK(!fits(&(struct plane){2,17,3,4,1,0},&h,418));
    CHECK(!fits(&(struct plane){2,17,3,1,4,0},&h,418));
    CHECK(!fits(&(struct plane){2,17,3,1,1,1},&h,418));
    printf("Passed %d checks for YUV offsets and llvmpipe import bounds\n", checks);
    return 0;
}
"""


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 check_import.py PATCHED_MESA_TREE")
    try:
        code = extract(Path(sys.argv[1]))
    except (OSError, ValueError):
        sys.exit("Expected a Mesa tree with the Android YUV import patch")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c",
                            "-", "-o", "check"], cwd=tmp, input=code, text=True, check=True)
            subprocess.run(["./check"], cwd=tmp, check=True)
    except (OSError, subprocess.CalledProcessError):
        sys.exit("Host import checks failed")
