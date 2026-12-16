/* Synthetic D3D9 functional test, not a hardware performance benchmark.
 *
 * Stage 1 (unchanged contract): device creation, clear, readback, present.
 *   Success prints D3D9_PROBE_CLEAR_READBACK_PRESENT_PASS.
 * Stage 2 (texture integrity, 2026-12-03): textured quads in the formats
 *   MA3-era content uses, managed pool with two mip levels, drawn 1:1 and at
 *   2:1 minification, read back and compared with CPU-known colours. This
 *   catches drivers that create a device and clear correctly but lose
 *   textures (observed with Gallium Nine on Intel t430 and NUC).
 *   Prints D3D9_TEXTURE_<case>=PASS|FAIL|SKIP per case, then either
 *   D3D9_PROBE_TEXTURE_PASS or D3D9_PROBE_TEXTURE_FAILED=<case>.
 * No MA3 code, assets or registration data are involved.
 */
#define COBJMACROS
#include <windows.h>
#include <d3d9.h>
#include <stdio.h>
#include <string.h>

#define TEX 64
#define TOL 12

typedef struct { float x, y, z, rhw, u, v; } VTX;

typedef struct {
    const char *name;
    D3DFORMAT format;
    D3DPOOL pool;
    int required;  /* unsupported => FAIL instead of SKIP */
    int luminance;
} CASE;

static const CASE cases[] = {
    {"A8R8G8B8", D3DFMT_A8R8G8B8, D3DPOOL_MANAGED, 1, 0},
    {"X8R8G8B8", D3DFMT_X8R8G8B8, D3DPOOL_MANAGED, 0, 0},
    {"R5G6B5", D3DFMT_R5G6B5, D3DPOOL_MANAGED, 0, 0},
    {"A1R5G5B5", D3DFMT_A1R5G5B5, D3DPOOL_MANAGED, 0, 0},
    {"A4R4G4B4", D3DFMT_A4R4G4B4, D3DPOOL_MANAGED, 0, 0},
    {"DXT1", D3DFMT_DXT1, D3DPOOL_MANAGED, 1, 0},
    {"DXT3", D3DFMT_DXT3, D3DPOOL_MANAGED, 0, 0},
    {"DXT5", D3DFMT_DXT5, D3DPOOL_MANAGED, 0, 0},
    {"L8", D3DFMT_L8, D3DPOOL_MANAGED, 0, 1},
    {"A8R8G8B8_DEFAULT", D3DFMT_A8R8G8B8, D3DPOOL_DEFAULT, 1, 0},
};

/* Quadrant colours (TL, TR, BL, BR) per mip level; channels are 0 or 255
 * only, so every format represents them exactly. */
static const unsigned int rgb_levels[2][4] = {
    {0xff0000u, 0x00ff00u, 0x0000ffu, 0xffffffu},
    {0x00ffffu, 0xff00ffu, 0xffff00u, 0x000000u},
};
static const unsigned int lum_levels[2][4] = {
    {0xffffffu, 0x000000u, 0x000000u, 0xffffffu},
    {0x000000u, 0xffffffu, 0xffffffu, 0x000000u},
};

static unsigned int quad_color(const CASE *c, unsigned int level, unsigned int x,
                               unsigned int y, unsigned int size)
{
    unsigned int q = (x >= size / 2 ? 1u : 0u) + (y >= size / 2 ? 2u : 0u);
    return c->luminance ? lum_levels[level][q] : rgb_levels[level][q];
}

static unsigned short to565(unsigned int c)
{
    return (unsigned short)((((c >> 16) & 0xffu) >> 3) << 11 |
                            (((c >> 8) & 0xffu) >> 2) << 5 | ((c & 0xffu) >> 3));
}

static unsigned short to1555(unsigned int c)
{
    return (unsigned short)(0x8000u | (((c >> 16) & 0xffu) >> 3) << 10 |
                            (((c >> 8) & 0xffu) >> 3) << 5 | ((c & 0xffu) >> 3));
}

static unsigned short to4444(unsigned int c)
{
    return (unsigned short)(0xf000u | (((c >> 16) & 0xffu) >> 4) << 8 |
                            (((c >> 8) & 0xffu) >> 4) << 4 | ((c & 0xffu) >> 4));
}

static void put_color_block(unsigned char *b, unsigned int c)
{
    unsigned short v = to565(c);
    b[0] = (unsigned char)(v & 0xffu); b[1] = (unsigned char)(v >> 8);
    b[2] = b[0]; b[3] = b[1];        /* color0 == color1, all indices 0 */
    b[4] = b[5] = b[6] = b[7] = 0;
}

static int fill_level(const CASE *c, IDirect3DTexture9 *t, unsigned int level)
{
    D3DLOCKED_RECT lr;
    unsigned int size = (unsigned int)TEX >> level, x, y;
    if (FAILED(IDirect3DTexture9_LockRect(t, level, &lr, NULL, 0))) return 0;
    if (c->format == D3DFMT_DXT1 || c->format == D3DFMT_DXT3 || c->format == D3DFMT_DXT5) {
        unsigned int bs = c->format == D3DFMT_DXT1 ? 8u : 16u;
        for (y = 0; y < size / 4; y++) {
            unsigned char *row = (unsigned char *)lr.pBits + (size_t)y * (size_t)lr.Pitch;
            for (x = 0; x < size / 4; x++) {
                unsigned char *b = row + (size_t)x * bs;
                unsigned int col = quad_color(c, level, x * 4, y * 4, size);
                if (c->format == D3DFMT_DXT3) {
                    memset(b, 0xff, 8);           /* explicit alpha, opaque */
                    b += 8;
                } else if (c->format == D3DFMT_DXT5) {
                    b[0] = 0xff; b[1] = 0xff;     /* alpha endpoints */
                    memset(b + 2, 0, 6);
                    b += 8;
                }
                put_color_block(b, col);
            }
        }
    } else {
        for (y = 0; y < size; y++) {
            unsigned char *row = (unsigned char *)lr.pBits + (size_t)y * (size_t)lr.Pitch;
            for (x = 0; x < size; x++) {
                unsigned int col = quad_color(c, level, x, y, size);
                switch (c->format) {
                case D3DFMT_A8R8G8B8:
                case D3DFMT_X8R8G8B8:
                    ((unsigned int *)row)[x] = 0xff000000u | col;
                    break;
                case D3DFMT_R5G6B5:
                    ((unsigned short *)row)[x] = to565(col);
                    break;
                case D3DFMT_A1R5G5B5:
                    ((unsigned short *)row)[x] = to1555(col);
                    break;
                case D3DFMT_A4R4G4B4:
                    ((unsigned short *)row)[x] = to4444(col);
                    break;
                case D3DFMT_L8:
                    row[x] = (unsigned char)(col & 0xffu);
                    break;
                default:
                    break;
                }
            }
        }
    }
    IDirect3DTexture9_UnlockRect(t, level);
    return 1;
}

static int near_color(unsigned int got, unsigned int want)
{
    int s;
    for (s = 0; s < 24; s += 8) {
        int a = (int)((got >> s) & 0xffu), b = (int)((want >> s) & 0xffu);
        if (a - b > TOL || b - a > TOL) return 0;
    }
    return 1;
}

static void quad(IDirect3DDevice9 *dev, float x0, float y0, float size)
{
    VTX v[4];
    float x1 = x0 + size - 0.5f, y1 = y0 + size - 0.5f;
    x0 -= 0.5f; y0 -= 0.5f;
    v[0].x = x0; v[0].y = y0; v[0].u = 0.0f; v[0].v = 0.0f;
    v[1].x = x1; v[1].y = y0; v[1].u = 1.0f; v[1].v = 0.0f;
    v[2].x = x0; v[2].y = y1; v[2].u = 0.0f; v[2].v = 1.0f;
    v[3].x = x1; v[3].y = y1; v[3].u = 1.0f; v[3].v = 1.0f;
    v[0].z = v[1].z = v[2].z = v[3].z = 0.5f;
    v[0].rhw = v[1].rhw = v[2].rhw = v[3].rhw = 1.0f;
    IDirect3DDevice9_DrawPrimitiveUP(dev, D3DPT_TRIANGLESTRIP, 2, v, sizeof(VTX));
}

/* Returns 1 PASS, 0 FAIL, -1 SKIP. */
static int texture_case(IDirect3D9 *d3d, IDirect3DDevice9 *dev, D3DFORMAT bb,
                        IDirect3DSurface9 *target, IDirect3DSurface9 *readback,
                        const CASE *c)
{
    IDirect3DTexture9 *tex = NULL, *staging = NULL;
    D3DLOCKED_RECT lock;
    unsigned int level, q, ok = 0;
    static const unsigned int cx[4] = {1, 3, 1, 3}, cy[4] = {1, 1, 3, 3};

    if (FAILED(IDirect3D9_CheckDeviceFormat(d3d, D3DADAPTER_DEFAULT, D3DDEVTYPE_HAL, bb, 0,
                                            D3DRTYPE_TEXTURE, c->format)))
        return c->required ? 0 : -1;
    if (c->pool == D3DPOOL_DEFAULT) {
        if (FAILED(IDirect3DDevice9_CreateTexture(dev, TEX, TEX, 2, 0, c->format,
                                                  D3DPOOL_SYSTEMMEM, &staging, NULL)))
            goto done;
        if (!fill_level(c, staging, 0) || !fill_level(c, staging, 1)) goto done;
        if (FAILED(IDirect3DDevice9_CreateTexture(dev, TEX, TEX, 2, 0, c->format,
                                                  D3DPOOL_DEFAULT, &tex, NULL)))
            goto done;
        if (FAILED(IDirect3DDevice9_UpdateTexture(dev, (IDirect3DBaseTexture9 *)staging,
                                                  (IDirect3DBaseTexture9 *)tex)))
            goto done;
    } else {
        if (FAILED(IDirect3DDevice9_CreateTexture(dev, TEX, TEX, 2, 0, c->format,
                                                  c->pool, &tex, NULL)))
            goto done;
        if (!fill_level(c, tex, 0) || !fill_level(c, tex, 1)) goto done;
    }
    if (FAILED(IDirect3DDevice9_Clear(dev, 0, NULL, D3DCLEAR_TARGET,
                                      D3DCOLOR_XRGB(0x12, 0x56, 0xab), 1.0f, 0)))
        goto done;
    if (FAILED(IDirect3DDevice9_BeginScene(dev))) goto done;
    IDirect3DDevice9_SetTexture(dev, 0, (IDirect3DBaseTexture9 *)tex);
    quad(dev, 0.0f, 0.0f, (float)TEX);                 /* level 0 at 1:1 */
    quad(dev, (float)TEX, 0.0f, (float)(TEX / 2));     /* 2:1 => level 1 */
    IDirect3DDevice9_SetTexture(dev, 0, NULL);
    if (FAILED(IDirect3DDevice9_EndScene(dev))) goto done;
    if (FAILED(IDirect3DDevice9_GetRenderTargetData(dev, target, readback))) goto done;
    if (FAILED(IDirect3DSurface9_LockRect(readback, &lock, NULL, D3DLOCK_READONLY))) goto done;
    ok = 1;
    for (level = 0; level < 2; level++) {
        unsigned int size = (unsigned int)TEX >> level, ox = level ? (unsigned int)TEX : 0u;
        for (q = 0; q < 4; q++) {
            unsigned int px = ox + cx[q] * size / 4, py = cy[q] * size / 4;
            unsigned int got = ((unsigned int *)((unsigned char *)lock.pBits +
                                (size_t)py * (size_t)lock.Pitch))[px];
            unsigned int want = c->luminance ? lum_levels[level][q] : rgb_levels[level][q];
            if (!near_color(got, want)) {
                printf("D3D9_TEXTURE_%s_MISMATCH=L%u/Q%u/got=%06x/want=%06x\n",
                       c->name, level, q, got & 0xffffffu, want);
                ok = 0;
                break;
            }
        }
        if (!ok) break;
    }
    IDirect3DSurface9_UnlockRect(readback);
done:
    if (tex) IDirect3DTexture9_Release(tex);
    if (staging) IDirect3DTexture9_Release(staging);
    return ok ? 1 : 0;
}

static const char *texture_stage(IDirect3D9 *d3d, IDirect3DDevice9 *dev, D3DFORMAT bb,
                                 IDirect3DSurface9 *target, IDirect3DSurface9 *readback)
{
    const char *failed = NULL;
    unsigned int i;
    IDirect3DDevice9_SetRenderState(dev, D3DRS_LIGHTING, FALSE);
    IDirect3DDevice9_SetRenderState(dev, D3DRS_ZENABLE, D3DZB_FALSE);
    IDirect3DDevice9_SetRenderState(dev, D3DRS_CULLMODE, D3DCULL_NONE);
    IDirect3DDevice9_SetRenderState(dev, D3DRS_ALPHABLENDENABLE, FALSE);
    IDirect3DDevice9_SetRenderState(dev, D3DRS_ALPHATESTENABLE, FALSE);
    IDirect3DDevice9_SetFVF(dev, D3DFVF_XYZRHW | D3DFVF_TEX1);
    IDirect3DDevice9_SetTextureStageState(dev, 0, D3DTSS_COLOROP, D3DTOP_SELECTARG1);
    IDirect3DDevice9_SetTextureStageState(dev, 0, D3DTSS_COLORARG1, D3DTA_TEXTURE);
    IDirect3DDevice9_SetTextureStageState(dev, 0, D3DTSS_ALPHAOP, D3DTOP_SELECTARG1);
    IDirect3DDevice9_SetTextureStageState(dev, 0, D3DTSS_ALPHAARG1, D3DTA_TEXTURE);
    IDirect3DDevice9_SetTextureStageState(dev, 1, D3DTSS_COLOROP, D3DTOP_DISABLE);
    IDirect3DDevice9_SetSamplerState(dev, 0, D3DSAMP_MINFILTER, D3DTEXF_POINT);
    IDirect3DDevice9_SetSamplerState(dev, 0, D3DSAMP_MAGFILTER, D3DTEXF_POINT);
    IDirect3DDevice9_SetSamplerState(dev, 0, D3DSAMP_MIPFILTER, D3DTEXF_POINT);
    IDirect3DDevice9_SetSamplerState(dev, 0, D3DSAMP_ADDRESSU, D3DTADDRESS_CLAMP);
    IDirect3DDevice9_SetSamplerState(dev, 0, D3DSAMP_ADDRESSV, D3DTADDRESS_CLAMP);
    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        int r = texture_case(d3d, dev, bb, target, readback, &cases[i]);
        printf("D3D9_TEXTURE_%s=%s\n", cases[i].name, r > 0 ? "PASS" : r < 0 ? "SKIP" : "FAIL");
        if (r == 0 && !failed) failed = cases[i].name;
    }
    return failed;
}

int main(void)
{
    IDirect3D9 *d3d=NULL;
    IDirect3DDevice9 *dev=NULL;
    IDirect3DSurface9 *target=NULL,*readback=NULL;
    D3DPRESENT_PARAMETERS pp;
    D3DADAPTER_IDENTIFIER9 id;
    D3DDISPLAYMODE mode;
    D3DSURFACE_DESC desc;
    D3DLOCKED_RECT lock;
    HWND window;
    int rc=1;
    const char *stage="WINDOW";
    const char *texfail="NOT_RUN";
    unsigned int color=0;
    window=CreateWindowExA(0,"STATIC","Fishtank D3D9 probe",WS_OVERLAPPEDWINDOW|WS_VISIBLE,
                           0,0,320,240,NULL,NULL,NULL,NULL);
    if (!window) goto done;
    stage="D3D9";
    d3d=Direct3DCreate9(D3D_SDK_VERSION);
    if (!d3d) goto done;
    stage="ADAPTER";
    if (FAILED(IDirect3D9_GetAdapterIdentifier(d3d,D3DADAPTER_DEFAULT,0,&id))) goto done;
    printf("D3D9_ADAPTER_VENDOR=%04lx\nD3D9_ADAPTER_DEVICE=%04lx\n",
           (unsigned long)id.VendorId,(unsigned long)id.DeviceId);
    if (FAILED(IDirect3D9_GetAdapterDisplayMode(d3d,D3DADAPTER_DEFAULT,&mode))) goto done;
    memset(&pp,0,sizeof(pp));
    pp.Windowed=TRUE; pp.SwapEffect=D3DSWAPEFFECT_DISCARD;
    pp.BackBufferWidth=128; pp.BackBufferHeight=128; pp.BackBufferFormat=mode.Format;
    pp.hDeviceWindow=window; pp.PresentationInterval=D3DPRESENT_INTERVAL_IMMEDIATE;
    stage="DEVICE";
    if (FAILED(IDirect3D9_CreateDevice(d3d,D3DADAPTER_DEFAULT,D3DDEVTYPE_HAL,window,
                         D3DCREATE_SOFTWARE_VERTEXPROCESSING,&pp,&dev))) goto done;
    stage="CLEAR";
    if (FAILED(IDirect3DDevice9_Clear(dev,0,NULL,D3DCLEAR_TARGET,
                                     D3DCOLOR_XRGB(0x12,0x56,0xab),1.0f,0))) goto done;
    stage="TARGET";
    if (FAILED(IDirect3DDevice9_GetRenderTarget(dev,0,&target))) goto done;
    if (FAILED(IDirect3DSurface9_GetDesc(target,&desc))) goto done;
    if (desc.Format!=D3DFMT_X8R8G8B8 && desc.Format!=D3DFMT_A8R8G8B8) goto done;
    stage="READBACK";
    if (FAILED(IDirect3DDevice9_CreateOffscreenPlainSurface(dev,desc.Width,desc.Height,
                         desc.Format,D3DPOOL_SYSTEMMEM,&readback,NULL))) goto done;
    if (FAILED(IDirect3DDevice9_GetRenderTargetData(dev,target,readback))) goto done;
    if (FAILED(IDirect3DSurface9_LockRect(readback,&lock,NULL,D3DLOCK_READONLY))) goto done;
    memcpy(&color,lock.pBits,sizeof(color));
    IDirect3DSurface9_UnlockRect(readback);
    if ((color&0xffffffu)!=0x1256abu) goto done;
    texfail=texture_stage(d3d,dev,mode.Format,target,readback);
    stage="PRESENT";
    if (FAILED(IDirect3DDevice9_Present(dev,NULL,NULL,NULL,NULL))) goto done;
    rc=0;
done:
    if (readback) IDirect3DSurface9_Release(readback);
    if (target) IDirect3DSurface9_Release(target);
    if (dev) IDirect3DDevice9_Release(dev);
    if (d3d) IDirect3D9_Release(d3d);
    if (window) DestroyWindow(window);
    if (texfail) printf("D3D9_PROBE_TEXTURE_FAILED=%s\n",texfail);
    else puts("D3D9_PROBE_TEXTURE_PASS");
    if (rc) printf("D3D9_PROBE_FAILED=%s\n",stage);
    else puts("D3D9_PROBE_CLEAR_READBACK_PRESENT_PASS");
    return rc;
}
