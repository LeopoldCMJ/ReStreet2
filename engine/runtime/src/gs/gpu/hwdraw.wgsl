// Hardware drawing trial: the graphics chip's triangles and sprites drawn by the card's fixed-function rasterizer.
// The vertex stage places the corners (GS pixel x,y is the centre of pixel x,y here, hence the + 0.5), the fixed-function part covers the pixels
// and interpolates colour, texture coordinates, fog and depth linearly in screen space (the chip does the same, w is 1 everywhere), and the
// fragment stage does what the chip does to ONE pixel after that (gs.wgsl, plot()): texture read, texture function, fog, alpha test.
// Blending, the depth test and the colour write mask are the card's own (render pipeline state), chosen per run by hw.cpp from the
// chip's ALPHA/TEST/ZBUF/FRAME registers. Textures come from the decoded copy (`decode` in gs.wgsl) in `decoded`, or, with DIRECT, are read
// straight from graphics memory by this shader (the same swizzle and palette rules as gs.wgsl: addr, convert, expand16).
// Rules used are the ones in gs.wgsl; nothing here comes from another emulator.

struct VIn {
    @location(0) pos: vec2<f32>,
    @location(1) z: f32,
    @location(2) col: vec4<f32>,
    @location(3) st: vec3<f32>,
    @location(4) fog: f32,
    @location(5) si: u32,
}

struct VOut {
    @builtin(position) pos: vec4<f32>,
    @location(0) col: vec4<f32>,
    @location(1) st: vec3<f32>,
    @location(2) fog: f32,
    @location(3) @interpolate(flat) si: u32,
    @location(4) @interpolate(flat) spr: u32,  // 1: a sprite (the corners' si carry kSpriteBit, hwdraw.cpp)
    // the setup words the pixel shader reads, read once per corner here: a storage read per word and pixel cost most of the time of the
    // untextured and kept-copy pipelines on Intel Gen9. w0: words 0, 7, 8, 9; w1: 14, 15, 18, 19; w2: 21, 24, 41, 42; w3: 40, 20, 43, 44
    @location(5) @interpolate(flat) w0: vec4<u32>,
    @location(6) @interpolate(flat) w1: vec4<u32>,
    @location(7) @interpolate(flat) w2: vec4<u32>,
    @location(8) @interpolate(flat) w3: vec4<u32>,
    @location(9) @interpolate(flat) w4: vec2<u32>,  // words 45, 46: the picture a TEX 5 setup reads through its memory layout (base; width | height << 16)
}

@group(0) @binding(0) var<storage, read> setups: array<u32>;
@group(0) @binding(1) var<storage, read> decoded: array<u32>;
@group(0) @binding(2) var<uniform> view: vec4<f32>;  // target width and height in the chip's pixels; w: the internal scale (0 or 1: none)
@group(0) @binding(3) var<storage, read> vram: array<u32>;  // graphics memory (the render passes never write it): scale x scale samples per word

// The internal scale (gpu.cpp PS2_SCALE): every word of graphics memory is held as scale x scale samples, the render targets are scale times
// the chip's size, and a target pixel (sample) sx, sy is the chip's point sx / scale, sy / scale (as the painter samples it, gs.wgsl).
fn hscale() -> u32 {
    return max(u32(view.w + 0.5), 1u);
}
// The place of the fragment's sample in its console pixel (set by shade): own_sub = (x, y) in samples, own_k = y * scale + x, the sample of a
// graphics memory word gs.wgsl reads for this pixel (fetch k). 0 outside shade (one sample, as before).
var<private> own_sub: vec2<i32> = vec2<i32>(0, 0);
var<private> own_k: u32 = 0u;
// setup word 41 bit 5 (set by shade): the picture spans its buffer's width in 64 x 32 pages, so a texel right of it is the picture's own
// pixel 32 rows down (the pages of a row continue in the next row of pages: (x - W, y + 32) per W), read from the card where that lies in it
var<private> edge_wrap: bool = false;

// A word of a kept decoded copy: one per texel, or (scaled: setup word 41 bit 3, pictures at the internal scale) every sample of every texel, the
// pixel's own sample as the read from memory takes it (raw_axes, own_k): texel (x, y), sample (sx, sy) at (y * n + sy) * (n << tw) + x * n + sx.
fn kept_word(dec: u32, tw: u32, x: u32, y: u32, scaled: bool) -> u32 {
    if (!scaled) {
        return decoded[dec + (y << tw) + x];
    }
    let n = hscale();
    return decoded[dec + (y * n + u32(own_sub.y)) * (n << tw) + x * n + u32(own_sub.x)];
}
@group(0) @binding(4) var<storage, read> tables: array<u32>;  // the swizzle tables of gs.wgsl
@group(0) @binding(5) var<storage, read> clut: array<u32>;  // the palettes, 512 entries per slot
@group(0) @binding(6) var src_tex: texture_2d<f32>;
@group(0) @binding(7) var atlas: texture_2d_array<f32>;  // the kept decoded textures (hwdraw.cpp live::Atlas): place in setup word 43, layer << 20 | y << 10 | x
@group(0) @binding(8) var atlas_sampler: sampler;      // bilinear, clamped  // the picture another target holds, when a shape's texture IS that picture (setup word 41 bit 0)

override ALPHA_ONLY: bool = false;  // the draw that writes only the alpha channel (raw alpha), for shapes that blend with their alpha as the factor
override PROBE: u32 = 0u;  // PS2_GPU_HW_PROBE (measuring aid, wrong picture): 1 = nearest sampling only, 3 = the depth draw does nothing, 4 = no texture, 5 = no shading, 7 / 8 = no texture where it is / is not a picture the card holds, 11 = no texture in the pipelines with every path (TEX 0)
override DIRECT: bool = false;  // textures are read from graphics memory here instead of from `decoded`
override BMODE: u32 = 0u;  // 0 the card blends the colour as it is, 1 the colour is moved down by whole levels (rounding), 2 / 3 the colour is the product floor / ceil(Cs * C), 4 Cs - ceil(Cs * C)
override BFAC: u32 = 0u;  // the chip's factor C: 0 the shape's alpha, 1 FIX (setup word 9); both count 0x80 as 1.0 and may be larger
override BINV: bool = false;  // BMODE 1: the card's factor for the colour is one minus the blend factor
override RND: f32 = 0.0;  // BMODE 1: the shift, in levels of the result (PS2_GPU_HW_ROUND, 0 = off)
override DEPTH_ONLY: bool = false;
override AMASK: bool = false;  // a partial mask of the alpha byte (hwdraw.cpp Look::amask): the kept bits (setup word 44) come from the target's shadow copy, bound as src_tex
override ATEST: bool = true;  // the alpha test is compiled in (hwdraw.cpp Look::atest); off: no discard, hidden pixels can be rejected before shading
override TEX: u32 = 0u;  // the texture paths compiled in (hwdraw.cpp Look::tex): 0 all, 1 none (the pipeline's shapes are untextured), 2 a kept decoded copy only,
                         // 3 a picture the card holds (src_tex; past its edge from memory), 4 graphics memory only, 5 a 32-bit picture on the card read
                         // through its memory layout (src_tex; raw_axes_pic)
override SCENE: u32 = 0u;  // the scene pass of the game's full-screen tint (gs.wgsl SCENE, PS2_SCENE): 1 colour and dither, 2 glow; only in that sprite's pipeline
override FINE: u32 = 7u;  // PS2_GPU_HW_FINE=<bits> (an A/B aid): 1 own sample, 2 bilinear between samples of drawn pictures, 4 sprite sampling; 0 as before 80d404e  // the second draw of a shape whose depth write depends on its alpha test: depth only, discards what failed

const STRIDE: u32 = 48u;
const F_TME: u32 = 2u;
const F_FGE: u32 = 4u;
const F_FST: u32 = 16u;
const F_ATE: u32 = 64u;
const F_TCC: u32 = 8192u;
const F_BILINEAR: u32 = 16384u;
const F_AEM: u32 = 32768u;
const F_FBA: u32 = 4096u;
const CLUT_ENTRIES: u32 = 512u;

@vertex
fn vs(v: VIn) -> VOut {
    var o: VOut;
    let half = 0.5 / f32(hscale());  // the card samples at pixel centres, the chip (and the painter) at the pixel's corner
    o.pos = vec4<f32>((v.pos.x + half) / view.x * 2.0 - 1.0, 1.0 - (v.pos.y + half) / view.y * 2.0, v.z, 1.0);
    o.col = v.col;
    o.st = v.st;
    o.fog = v.fog;
    o.si = v.si & 0x7FFFFFFFu;
    o.spr = v.si >> 31u;
    let b = o.si * STRIDE;
    o.w0 = vec4<u32>(setups[b], setups[b + 7u], setups[b + 8u], setups[b + 9u]);
    o.w1 = vec4<u32>(setups[b + 14u], setups[b + 15u], setups[b + 18u], setups[b + 19u]);
    o.w2 = vec4<u32>(setups[b + 21u], setups[b + 24u], setups[b + 41u], setups[b + 42u]);
    // Replacement textures use enlarged texel coordinates. STQ already scales with w1.y.
    let hd = o.w2.z >> 6u;
    if (hd != 0u && (o.w0.x & F_FST) != 0u) {
        o.st = vec3<f32>(v.st.xy * f32(1u << hd), v.st.z);
    }
    o.w3 = vec4<u32>(setups[b + 40u], setups[b + 20u], setups[b + 43u], setups[b + 44u]);
    o.w4 = vec2<u32>(setups[b + 45u], setups[b + 46u]);
    return o;
}

fn wrap_coord(v: i32, size: i32, m: u32, mn: u32, mx: u32) -> i32 {
    switch m {
        case 0u {
            return v & (size - 1);
        }
        case 1u {
            return clamp(v, 0, size - 1);
        }
        case 2u {
            return clamp(v, i32(mn), i32(mx));
        }
        default {
            return i32((u32(v) & mn) | mx);
        }
    }
}

fn unpack(c: u32) -> vec4<f32> {
    return vec4<f32>(vec4<u32>(c & 0xFFu, (c >> 8u) & 0xFFu, (c >> 16u) & 0xFFu, c >> 24u));
}


// ---- Reading a texel straight from graphics memory (the rules of gs.wgsl: addr, convert, expand16). Everything about a texture sits in the
// setup: the format words of the texture at [25..29] (base, pages per row, table, bits, mask), PSM [14], palette format [16], palette offset
// [17], alpha values [20], palette slot [22].
struct Fmt {
    base: u32,
    per_row: u32,
    table: u32,
    bits: u32,
    mask: u32,
}

struct Loc {
    word: u32,
    shift: u32,
    mask: u32,
}

struct Tex {
    tf: Fmt,
    tpsm: u32,
    cpsm: u32,
    csa: u32,
    cbase: u32,  // first palette entry of this texture: 512 per slot, plus 16 per palette offset for 4-bit textures
    ta0: u32,
    ta1: u32,
    aem: bool,
}

fn load_tex(b: u32) -> Tex {
    var t: Tex;
    t.tf = Fmt(setups[b + 25u], setups[b + 26u], setups[b + 27u], setups[b + 28u], setups[b + 29u]);
    t.tpsm = setups[b + 14u];
    t.cpsm = setups[b + 16u];
    t.csa = setups[b + 17u];
    t.cbase = setups[b + 22u] * CLUT_ENTRIES;
    if (t.tpsm == 0x14u || t.tpsm == 0x24u || t.tpsm == 0x2Cu) {
        t.cbase += (t.csa & 15u) * 16u;
    }
    t.ta0 = setups[b + 20u] & 0xFFu;
    t.ta1 = (setups[b + 20u] >> 8u) & 0xFFu;
    t.aem = (setups[b] & F_AEM) != 0u;
    return t;
}

// The chip's address of a texel is a sum of three parts: the page of the x part, the page of the y part, and the position inside the page from a
// table (gs.wgsl, addr()). The two page parts and the table row depend on x or y alone, so a bilinear sample works them out twice, not four times.
struct Axis {
    lo: u32,    // x: position inside the page (column); y: the table row, already shifted by the page width
    page: u32,  // x: byte offset of the page column; y: the memory base plus the byte offset of the page row
}

fn axis_x(t: Tex, x: u32) -> Axis {
    let pws = t.tf.bits & 15u;
    return Axis(x & ((1u << pws) - 1u), (x >> pws) * 8192u);
}

fn axis_y(t: Tex, y: u32) -> Axis {
    let pws = t.tf.bits & 15u;
    let phs = (t.tf.bits >> 4u) & 15u;
    return Axis((y & ((1u << phs) - 1u)) << pws, t.tf.base + (y >> phs) * t.tf.per_row * 8192u);
}

// the raw texel (palette index, 16-bit colour or 32-bit colour) at one position, no branches, so the four taps of a bilinear sample can be in flight together
fn raw_axes(t: Tex, ax: Axis, ay: Axis) -> u32 {
    let f = t.tf;
    let n = tables[f.table + ay.lo + ax.lo];
    let nbit = (f.bits >> 10u) & 1u;
    let a = ax.page + ay.page + (n >> nbit);
    let shift = (f.bits >> 11u) + (a & ((f.bits >> 8u) & 3u)) * 8u + (n & nbit) * 4u;
    let sc = hscale();
    return (vram[((a & 0x3FFFFFu) >> 2u) * sc * sc + own_k] >> shift) & f.mask;  // the pixel's own sample of the word (gs.wgsl fetch k; an uploaded texture has the same value in all)
}

// raw_axes on one sample k of the word (the depth load reads each sample of the depth buffer)
fn raw_axes_k(t: Tex, ax: Axis, ay: Axis, k: u32) -> u32 {
    let f = t.tf;
    let n = tables[f.table + ay.lo + ax.lo];
    let nbit = (f.bits >> 10u) & 1u;
    let a = ax.page + ay.page + (n >> nbit);
    let shift = (f.bits >> 11u) + (a & ((f.bits >> 8u) & 3u)) * 8u + (n & nbit) * 4u;
    let sc = hscale();
    return (vram[((a & 0x3FFFFFu) >> 2u) * sc * sc + k] >> shift) & f.mask;
}

// raw_axes, but the word comes from the 32-bit picture bound as src_tex where the texel's word lies in it (TEX 5, hwdraw.cpp pick_layout_source): the word's
// place in the picture's pages (base pic.x in blocks, pic.y & 0xFFFF pages a row), then in its page the 32-bit layout taken backwards: blocks of 8 x 8 in an 8 x 4
// grid (block bits: x0 y0 x1 y1 x2), in a block 4 columns of 8 x 2 (word bits: x0 y0 x1 x2, then the column), and the pixel's own sample. A word past the picture's
// height is read from memory (memory holds it: nothing drew it there).
fn raw_axes_pic(t: Tex, ax: Axis, ay: Axis, pic: vec2<u32>) -> u32 {
    let f = t.tf;
    let n = tables[f.table + ay.lo + ax.lo];
    let nbit = (f.bits >> 10u) & 1u;
    let a = ax.page + ay.page + (n >> nbit);
    let shift = (f.bits >> 11u) + (a & ((f.bits >> 8u) & 3u)) * 8u + (n & nbit) * 4u;
    let off = ((a & 0x3FFFFFu) >> 2u) - pic.x * 64u;
    let per_row = pic.y & 0xFFFFu;
    let page = off / 2048u;
    let within = off % 2048u;
    let bl = within / 64u;
    let w = within % 64u;
    let px = (page % per_row) * 64u + ((bl & 1u) | (((bl >> 2u) & 1u) << 1u) | ((bl >> 4u) << 2u)) * 8u + ((w & 1u) | (((w >> 2u) & 3u) << 1u));
    let py = (page / per_row) * 32u + (((bl >> 1u) & 1u) | (((bl >> 3u) & 1u) << 1u)) * 8u + ((w >> 1u) & 1u) + (w >> 4u) * 2u;
    let sc = hscale();
    if (off >= 0x100000u || py >= (pic.y >> 16u)) {
        return (vram[((a & 0x3FFFFFu) >> 2u) * sc * sc + own_k] >> shift) & f.mask;
    }
    let c = vec4<u32>(clamp(textureLoad(src_tex, vec2<i32>(i32(px * sc) + own_sub.x, i32(py * sc) + own_sub.y), 0) * 255.0 + vec4<f32>(0.5), vec4<f32>(0.0), vec4<f32>(255.0)));
    return ((c.x | (c.y << 8u) | (c.z << 16u) | (c.w << 24u)) >> shift) & f.mask;
}

// A texel of a picture the card holds (hw.cpp: same base address, same width, a format whose texel can be rebuilt from the four channels). The channels are
// the raw texel as graphics memory would hold it: 32-bit colour as it is; 16-bit colour cut to 5/5/5/1 bits (what the chip stores, so a picture that was
// blended in 8 bits reads as the chip would read it); then the usual convert() of the texture's own format (24-bit: texture alpha, 16-bit: expand16).
fn target_raw(t: Tex, x: i32, y: i32) -> u32 {
    // the picture is at the internal scale: the texel's sample at the pixel's own place in its console pixel, as gs.wgsl reads sample k (a 1:1
    // copy keeps every sample; the first sample alone made pictures the game draws and reads again, its backgrounds and effects, 1x)
    return target_raw_at(t, vec2<i32>(x, y) * i32(hscale()) + own_sub);
}

// target_raw at one sample position p of the picture (in samples)
fn target_raw_at(t: Tex, ps: vec2<i32>) -> u32 {
    let p = min(ps, vec2<i32>(textureDimensions(src_tex)) - vec2<i32>(1, 1));  // only reached past the edge with PS2_GPU_HW_OVERSHOOT=1
    let c = vec4<u32>(clamp(textureLoad(src_tex, p, 0) * 255.0 + vec4<f32>(0.5), vec4<f32>(0.0), vec4<f32>(255.0)));
    if (t.tpsm == 0x02u || t.tpsm == 0x0Au) {
        return ((c.x >> 3u) & 31u) | (((c.y >> 3u) & 31u) << 5u) | (((c.z >> 3u) & 31u) << 10u) | ((c.w >> 7u) << 15u);
    }
    // indices in the top byte of a 32-bit picture: its alpha channel (8 bits, the low or the high nibble), as raw_axes reads them from memory
    if (t.tpsm == 0x1Bu) {
        return c.w;
    }
    if (t.tpsm == 0x24u) {
        return c.w & 15u;
    }
    if (t.tpsm == 0x2Cu) {
        return c.w >> 4u;
    }
    return c.x | (c.y << 8u) | (c.z << 16u) | (c.w << 24u);
}

// target_texel before convert(): the raw texel from the card, or from memory past the picture's edge (so that four taps share one convert4)
fn target_raw_edge(t: Tex, x: u32, y: u32, edge_mem: bool) -> u32 {
    let d = textureDimensions(src_tex) / hscale();
    if (edge_mem && (x >= d.x || y >= d.y)) {
        if (edge_wrap && x >= d.x && y < d.y) {
            let r = x / d.x;
            let py = y + 32u * r;
            if (py < d.y) {
                return target_raw(t, i32(x - r * d.x), i32(py));
            }
        }
        return raw_axes(t, axis_x(t, x), axis_y(t, y));
    }
    return target_raw(t, i32(x), i32(y));
}

// edge_mem (setup word 41 bit 1): a texel past the picture's edge is read from graphics memory (the card path made sure memory is current there), not clamped to the edge
fn target_texel(t: Tex, x: u32, y: u32, edge_mem: bool) -> vec4<f32> {
    let d = textureDimensions(src_tex) / hscale();
    if (edge_mem && (x >= d.x || y >= d.y)) {
        if (edge_wrap && x >= d.x && y < d.y) {
            let r = x / d.x;
            let py = y + 32u * r;
            if (py < d.y) {
                return unpack(convert(t, target_raw(t, i32(x - r * d.x), i32(py))));
            }
        }
        return texel_axes(t, axis_x(t, x), axis_y(t, y));
    }
    return unpack(convert(t, target_raw(t, i32(x), i32(y))));
}

// The wrap of a setup's texture coordinates (wrap_coord per axis)
struct Wrap {
    sw: i32,
    sh: i32,
    mu: u32,
    mv: u32,
    minu: u32,
    maxu: u32,
    minv: u32,
    maxv: u32,
}

// One tap of a texture the GS drew at the internal scale, by its position in samples (gs.wgsl tap_upscaled): the texel, wrapped as the
// setup says, then the sample in it; from the picture on the card, or from graphics memory (past its edge with edge_mem, or not on the card).
fn fine_tap(t: Tex, hx: i32, hy: i32, w: Wrap, from_target: bool, edge_mem: bool) -> vec4<f32> {
    let n = i32(hscale());
    let tx = select(hx / n, (hx - n + 1) / n, hx < 0);
    let ty = select(hy / n, (hy - n + 1) / n, hy < 0);
    let sx = hx - tx * n;
    let sy = hy - ty * n;
    let x = u32(wrap_coord(tx, w.sw, w.mu, w.minu, w.maxu));
    let y = u32(wrap_coord(ty, w.sh, w.mv, w.minv, w.maxv));
    if (from_target) {
        let d = textureDimensions(src_tex) / hscale();
        if (!edge_mem || (x < d.x && y < d.y)) {
            return unpack(convert(t, target_raw_at(t, vec2<i32>(i32(x) * n + sx, i32(y) * n + sy))));
        }
        if (edge_wrap && x >= d.x && y < d.y) {
            let r = x / d.x;
            let py = y + 32u * r;
            if (py < d.y) {
                return unpack(convert(t, target_raw_at(t, vec2<i32>(i32(x - r * d.x) * n + sx, i32(py) * n + sy))));
            }
        }
    }
    return unpack(convert(t, raw_axes_k(t, axis_x(t, x), axis_y(t, y), u32(sy * n + sx))));
}

// Bilinear between the samples of a picture the GS drew (gs.wgsl sample_upscaled), fu / fv in samples with the half sample taken off. The two
// columns and rows of samples it reads mostly lie in one texel each way: the texel, its wrap and its address are worked out once per column
// and row, and the four raw texels converted together (convert4), as the plain bilinear read does; the same result as four fine_tap.
fn fine_bilinear(t: Tex, fu: f32, fv: f32, w: Wrap, from_target: bool, edge_mem: bool) -> vec4<f32> {
    let n = i32(hscale());
    let hx = i32(floor(fu));
    let hy = i32(floor(fv));
    let fx = fu - f32(hx);
    let fy = fv - f32(hy);
    let tx0 = select(hx / n, (hx - n + 1) / n, hx < 0);
    let ty0 = select(hy / n, (hy - n + 1) / n, hy < 0);
    let sx0 = hx - tx0 * n;
    let sy0 = hy - ty0 * n;
    let nx = sx0 + 1 == n;  // the next sample is in the next texel
    let ny = sy0 + 1 == n;
    let sx1 = select(sx0 + 1, 0, nx);
    let sy1 = select(sy0 + 1, 0, ny);
    let x0 = u32(wrap_coord(tx0, w.sw, w.mu, w.minu, w.maxu));
    let y0 = u32(wrap_coord(ty0, w.sh, w.mv, w.minv, w.maxv));
    var x1 = x0;
    var y1 = y0;
    if (nx) {
        x1 = u32(wrap_coord(tx0 + 1, w.sw, w.mu, w.minu, w.maxu));
    }
    if (ny) {
        y1 = u32(wrap_coord(ty0 + 1, w.sh, w.mv, w.minv, w.maxv));
    }
    var c: vec4<u32>;
    if (from_target) {
        let d = textureDimensions(src_tex) / hscale();
        if (edge_mem && (max(x0, x1) >= d.x || max(y0, y1) >= d.y)) {  // a tap past the picture's edge: each from where it is (rare)
            let top = mix(fine_tap(t, hx, hy, w, true, true), fine_tap(t, hx + 1, hy, w, true, true), fx);
            let bottom = mix(fine_tap(t, hx, hy + 1, w, true, true), fine_tap(t, hx + 1, hy + 1, w, true, true), fx);
            return mix(top, bottom, fy);
        }
        let r = vec4<u32>(target_raw_at(t, vec2<i32>(i32(x0) * n + sx0, i32(y0) * n + sy0)), target_raw_at(t, vec2<i32>(i32(x1) * n + sx1, i32(y0) * n + sy0)),
                          target_raw_at(t, vec2<i32>(i32(x0) * n + sx0, i32(y1) * n + sy1)), target_raw_at(t, vec2<i32>(i32(x1) * n + sx1, i32(y1) * n + sy1)));
        c = convert4(t, r);
    } else {
        let ax0 = axis_x(t, x0);
        let ay0 = axis_y(t, y0);
        var ax1 = ax0;
        var ay1 = ay0;
        if (nx) {
            ax1 = axis_x(t, x1);
        }
        if (ny) {
            ay1 = axis_y(t, y1);
        }
        c = convert4(t, vec4<u32>(raw_axes_k(t, ax0, ay0, u32(sy0 * n + sx0)), raw_axes_k(t, ax1, ay0, u32(sy0 * n + sx1)),
                                  raw_axes_k(t, ax0, ay1, u32(sy1 * n + sx0)), raw_axes_k(t, ax1, ay1, u32(sy1 * n + sx1))));
    }
    let top = mix(unpack(c.x), unpack(c.y), fx);
    let bottom = mix(unpack(c.z), unpack(c.w), fx);
    return mix(top, bottom, fy);
}

// ---- The scene pass (gs.wgsl enhance, same numbers): the tint sprite reads its own frame, here the copy bound as src_tex. x, y are the console
// pixel, fx, fy the target pixel (the place of the sample). Contact shadows read depth and stay with the painter (gpu.cpp routes them there).
fn scene_ign(x: i32, y: i32) -> f32 {
    return fract(52.9829189 * fract(0.06711056 * f32(x) + 0.00583715 * f32(y)));
}

fn scene_texel(t: Tex, x: i32, y: i32) -> vec3<f32> {
    let n = i32(hscale());
    let d = min(vec2<i32>(textureDimensions(src_tex)) / n - vec2<i32>(1, 1), vec2<i32>(511, 511));
    let p = clamp(vec2<i32>(x, y), vec2<i32>(0, 0), d);
    return unpack(convert(t, target_raw_at(t, p * n))).rgb / 255.0;  // the texel's first sample, as gs.wgsl reads sample 0
}

fn scene_glow(t: Tex, x: i32, y: i32, noise: f32) -> vec3<f32> {
    var sum = vec3<f32>(0.0);
    for (var i = 0u; i < 5u; i = i + 1u) {
        let angle = (f32(i) + noise) * 2.3999632;
        let r = 18.0 * sqrt((f32(i) + noise) / 5.0);
        let c = scene_texel(t, x + i32(round(cos(angle) * r)), y + i32(round(sin(angle) * r)));
        sum = sum + c * max(dot(c, vec3<f32>(0.299, 0.587, 0.114)) - 0.6, 0.0) * (1.0 - r / 22.0);
    }
    return sum * 0.36;
}

fn scene_enhance(t: Tex, x: i32, y: i32, fx: i32, fy: i32, rgb: vec3<f32>) -> vec3<f32> {
    let noise = scene_ign(fx, fy);
    var c = rgb;
    if ((SCENE & 2u) != 0u) {
        let g = scene_glow(t, x, y, noise);
        c = c + g * (vec3<f32>(1.0) - c) * clamp(max(c.r, max(c.g, c.b)) * 16.0 - 0.4, 0.0, 1.0);  // not into black bars
    }
    if ((SCENE & 1u) != 0u) {
        c = clamp(c, vec3<f32>(0.0), vec3<f32>(1.0));
        let l = dot(c, vec3<f32>(0.299, 0.587, 0.114));
        c = mix(vec3<f32>(l), c, 1.08);
        c = max(c, vec3<f32>(0.0));
        let curve = c * c * (vec3<f32>(3.0) - 2.0 * c);
        c = mix(c, curve, 0.17);
        c = c * 1.03 + vec3<f32>(noise - 0.5) / 255.0;
    }
    return c;
}

fn texel_axes(t: Tex, ax: Axis, ay: Axis) -> vec4<f32> {
    return unpack(convert(t, raw_axes(t, ax, ay)));
}

// convert() for four raw texels at once: the palette reads of the four taps are issued together
fn convert4(t: Tex, r: vec4<u32>) -> vec4<u32> {
    switch t.tpsm {
        case 0x13u, 0x1Bu, 0x14u, 0x24u, 0x2Cu {
            var m = 255u;
            if (t.tpsm == 0x14u || t.tpsm == 0x24u || t.tpsm == 0x2Cu) {
                m = 15u;
            }
            let i = vec4<u32>(t.cbase) + (r & vec4<u32>(m));
            var e = vec4<u32>(clut[i.x], clut[i.y], clut[i.z], clut[i.w]);
            if (t.cpsm != 0u && t.cpsm != 1u) {
                e = vec4<u32>(expand16(e.x, t), expand16(e.y, t), expand16(e.z, t), expand16(e.w, t));
            }
            return e;
        }
        default {
            return vec4<u32>(convert(t, r.x), convert(t, r.y), convert(t, r.z), convert(t, r.w));
        }
    }
}

fn expand16(c: u32, t: Tex) -> u32 {
    let r = (c & 0x1Fu) << 3u;
    let g = ((c >> 5u) & 0x1Fu) << 3u;
    let b = ((c >> 10u) & 0x1Fu) << 3u;
    var a = t.ta0;
    if ((c & 0x8000u) != 0u) {
        a = t.ta1;
    } else if (t.aem && (c & 0x7FFFu) == 0u) {
        a = 0u;
    }
    return r | (g << 8u) | (b << 16u) | (a << 24u);
}

fn convert(t: Tex, raw: u32) -> u32 {
    switch t.tpsm {
        case 0x00u, 0x30u {
            return raw;
        }
        case 0x01u, 0x31u {
            var a = t.ta0;
            if (t.aem && (raw & 0xFFFFFFu) == 0u) {
                a = 0u;
            }
            return (raw & 0xFFFFFFu) | (a << 24u);
        }
        case 0x02u, 0x0Au, 0x32u, 0x3Au {
            return expand16(raw, t);
        }
        case 0x13u, 0x1Bu {
            let e = clut[t.cbase + (raw & 255u)];
            if (t.cpsm == 0u || t.cpsm == 1u) {
                return e;
            }
            return expand16(e, t);
        }
        case 0x14u, 0x24u, 0x2Cu {
            let e = clut[t.cbase + (raw & 15u)];
            if (t.cpsm == 0u || t.cpsm == 1u) {
                return e;
            }
            return expand16(e, t);
        }
        default {
            return raw;
        }
    }
}

// What the chip does to one pixel: colour (0..255 per channel, as floats), the raw alpha, and, for the dual-source draw, the card's blend factor
// (the shape alpha counted with 0x80 as 1.0, `factor`) and whether the alpha channel is written (`awrite`: 0 where a failed alpha test keeps the old alpha).
struct Shaded {
    rgb: vec3<f32>,
    alpha: f32,
    factor: f32,
    awrite: f32,
}

fn shade(in: VOut) -> Shaded {
    if (DEPTH_ONLY && PROBE == 3u) {  // measuring aid (wrong picture): the depth draw does nothing, so what is left is the cost of the triangles themselves
        var none: Shaded;
        return none;
    }
    let b = in.si * STRIDE;
    let flags = in.w0.x;
    // the texture coordinates' steps per target pixel (here, in uniform control flow): a sprite's are constant
    let dsx = dpdx(in.st);
    let dsy = dpdy(in.st);
    let n_sc = hscale();
    let at = vec2<u32>(in.pos.xy);
    if ((FINE & 1u) != 0u) {
        own_sub = vec2<i32>(at % vec2<u32>(n_sc, n_sc));
        own_k = u32(own_sub.y) * n_sc + u32(own_sub.x);
    }
    let modes = in.w0.y;
    var r = i32(in.col.x + 0.001);
    var g = i32(in.col.y + 0.001);
    var bl = i32(in.col.z + 0.001);
    var a = i32(in.col.w + 0.001);
    let probe_src = (in.w2.z & 1u) != 0u;  // PROBE 7 / 8 (wrong picture): no texture where it is a picture the card holds / where it is not
    if ((flags & F_TME) != 0u && TEX != 1u && PROBE != 4u && !(PROBE == 11u && TEX == 0u) && !(PROBE == 7u && probe_src) && !(PROBE == 8u && !probe_src)) {  // PROBE 4 (wrong picture): no texture at all, the cost of the rest
        let tw = in.w1.y & 0xFFu;
        let th = in.w1.y >> 8u;
        var u: f32;
        var vv: f32;
        if ((flags & F_FST) != 0u) {
            u = in.st.x / 16.0;
            vv = in.st.y / 16.0;
        } else {
            var q = in.st.z;
            if (q == 0.0) {
                q = 1.0;
            }
            u = in.st.x / q * f32(1u << tw);
            vv = in.st.y / q * f32(1u << th);
        }
        // gs.wgsl shade_at for sprites, upscaled: a sprite's sample stands for its own place in the console pixel, its centre less the half
        // pixel the corner is from the middle (the GS samples at the corner and 2D art is laid out for that), so a 1:1 copy of a picture drawn
        // at the scale reads each of its samples exactly. The card's place is the sample's corner: without the shift a 1:1 copy read half
        // way between two samples at 2x and every copy of a copy (FIFA Street 2's floor and effects) blurred. A sprite that maps whole
        // texels to whole console pixels or more (point sampling of art the GS did not draw) reads each pixel's texel at the pixel's corner
        // for all its samples, a stretched unfiltered one too (STRETCH_NATIVE: games unpack data so).
        if ((FINE & 4u) != 0u && n_sc > 1u && in.spr != 0u) {
            var du = dsx.x;
            var dv = dsy.y;
            if ((flags & F_FST) != 0u) {
                du = du / 16.0;
                dv = dv / 16.0;
            } else {
                let qq = select(in.st.z, 1.0, in.st.z == 0.0);
                du = du / qq * f32(1u << tw);
                dv = dv / qq * f32(1u << th);
            }
            let tpsm = in.w1.x;
            let direct_fmt = tpsm == 0x00u || tpsm == 0x01u || tpsm == 0x02u || tpsm == 0x0Au || tpsm >= 0x30u;
            let drawn = (in.w2.z & 5u) != 0u;
            let nearest = (flags & F_BILINEAR) == 0u;
            let point = !drawn && (in.w2.z >> 6u) == 0u && (nearest || direct_fmt);
            let stretched = point && nearest && direct_fmt;
            let sf = f32(n_sc);
            let centre = 0.5 - 0.5 * sf;  // in target pixels: (0.5 / scale - 0.5) console pixels
            if (stretched || (point && abs(du) * sf >= 0.999)) {
                u = u - du * f32(own_sub.x);
            } else {
                u = u + du * centre;
            }
            if (stretched || (point && abs(dv) * sf >= 0.999)) {
                vv = vv - dv * f32(own_sub.y);
            } else {
                vv = vv + dv * centre;
            }
        }
        let dec = in.w2.y;
        let mu = (modes >> 24u) & 3u;
        let mv = (modes >> 26u) & 3u;
        let minu = in.w1.z & 0xFFFFu;
        let maxu = in.w1.z >> 16u;
        let minv = in.w1.w & 0xFFFFu;
        let maxv = in.w1.w >> 16u;
        let sw = i32(1u << tw);
        let sh = i32(1u << th);
        let from_target = TEX == 3u || (TEX != 2u && TEX != 4u && TEX != 5u && DIRECT && (in.w2.z & 1u) != 0u);
        // a kept decoded copy of an uploaded texture (gpu.cpp plan_card_decodes): one read per tap instead of the table, the word and the palette,
        // and none of the texture's format words
        let cached = TEX == 2u || (TEX != 4u && TEX != 5u && DIRECT && !from_target && dec != 0xFFFFFFFFu);
        let kscaled = (in.w2.z & 8u) != 0u;
        // its place in the card's texture array (TEX 2 only): the card's filter where the four taps lie inside it
        let aloc = in.w3.z;
        let in_atlas = TEX == 2u && aloc != 0xFFFFFFFFu;
        let a_at = vec2<i32>(i32(aloc & 1023u), i32((aloc >> 10u) & 1023u));
        let a_layer = i32(aloc >> 20u);
        var tex: Tex;
        if (DIRECT && !cached) {
            tex = load_tex(b);
        }
        let edge_mem = TEX != 2u && TEX != 4u && TEX != 5u && (in.w2.z & 2u) != 0u;
        edge_wrap = (in.w2.z & 32u) != 0u;
        var t: vec4<f32>;
        // The filter by the GS's level of detail (gs.wgsl mip_pick, TEX1 in setup word 42): magnified (LOD <= 0) MMAG's, reduced MMIN's
        // (level 0 only: a setup that reads higher levels takes level 0's filter). Without it every pixel took MMAG's bilinear, and a far
        // floor with MMIN nearest (FIFA Street 2's pitch) was blurred.
        var bilinear = (flags & F_BILINEAR) != 0u;
        let mip = in.w2.w;
        if (mip != 0u) {
            let lk = f32(bitcast<i32>(((mip >> 16u) & 0xFFFu) << 20u) >> 20u) / 16.0;
            var lod = lk;
            if ((mip & 1u) == 0u) {
                var q = 1.0;
                if ((flags & F_FST) == 0u && in.st.z != 0.0) {
                    q = in.st.z;
                }
                lod = log2(1.0 / abs(q)) * f32(1u << ((mip >> 8u) & 3u)) + lk;
            }
            let mmin = (mip >> 5u) & 7u;
            if (!(lod > 0.0)) {
                bilinear = ((mip >> 4u) & 1u) != 0u;
            } else {
                bilinear = mmin == 1u || mmin >= 4u;
            }
        }
        if (!bilinear || PROBE == 1u) {
            // At non-binary scales sprite interpolation can land just below a whole
            // texel. Keep a 1:1 data copy on the same texel across all its samples.
            if (in.spr != 0u && n_sc == 3u) {
                u = select(u, round(u), abs(u - round(u)) < 0.00025);
                vv = select(vv, round(vv), abs(vv - round(vv)) < 0.00025);
            }
            let x = u32(wrap_coord(i32(floor(u)), sw, mu, minu, maxu));
            let y = u32(wrap_coord(i32(floor(vv)), sh, mv, minv, maxv));
            if (from_target) {
                t = target_texel(tex, x, y, edge_mem);
            } else if (in_atlas) {
                t = floor(textureLoad(atlas, a_at + vec2<i32>(i32(x), i32(y)), a_layer, 0) * 255.0 + vec4<f32>(0.5));
            } else if (cached) {
                t = unpack(kept_word(dec, tw, x, y, kscaled));
            } else if (TEX == 5u) {
                t = unpack(convert(tex, raw_axes_pic(tex, axis_x(tex, x), axis_y(tex, y), in.w4)));
            } else if (DIRECT) {
                t = texel_axes(tex, axis_x(tex, x), axis_y(tex, y));
            } else {
                t = unpack(decoded[dec + (y << tw) + x]);
            }
        } else if (TEX != 2u && TEX != 5u && (FINE & 2u) != 0u && DIRECT && n_sc > 1u && (from_target || (in.w2.z & 4u) != 0u) && (flags & F_BILINEAR) != 0u) {
            // a texture the GS drew at the internal scale (on the card, or written back; gpu.cpp kUpscaledSource): bilinear between its
            // own samples (gs.wgsl sample_upscaled), not between whole texels read at one sample
            let wr = Wrap(sw, sh, mu, mv, minu, maxu, minv, maxv);
            let fu = u * f32(n_sc) - 0.5;
            let fv = vv * f32(n_sc) - 0.5;
            t = floor(clamp(fine_bilinear(tex, fu, fv, wr, from_target, edge_mem) + vec4<f32>(0.5), vec4<f32>(0.0), vec4<f32>(255.0)));
        } else if (in_atlas && mu <= 1u && mv <= 1u && floor(u - 0.5) >= 0.0 && floor(vv - 0.5) >= 0.0 && floor(u - 0.5) < f32(sw - 1) && floor(vv - 0.5) < f32(sh - 1)) {
            // all four taps inside the texture: the card's bilinear filter (its weights are rounded to its own precision)
            let p = (vec2<f32>(a_at) + vec2<f32>(u, vv)) / f32(1024u);
            t = floor(clamp(textureSampleLevel(atlas, atlas_sampler, p, a_layer, 0.0) * 255.0 + vec4<f32>(0.5), vec4<f32>(0.0), vec4<f32>(255.0)));
        } else {
            let uu = u - 0.5;
            let vf = vv - 0.5;
            let x0 = i32(floor(uu));
            let y0 = i32(floor(vf));
            let xa = u32(wrap_coord(x0, sw, mu, minu, maxu));
            let xb = u32(wrap_coord(x0 + 1, sw, mu, minu, maxu));
            let ya = u32(wrap_coord(y0, sh, mv, minv, maxv));
            let yb = u32(wrap_coord(y0 + 1, sh, mv, minv, maxv));
            let fx = uu - f32(x0);
            let fy = vf - f32(y0);
            var t00: vec4<f32>;
            var t10: vec4<f32>;
            var t01: vec4<f32>;
            var t11: vec4<f32>;
            if (from_target) {
                let c = convert4(tex, vec4<u32>(target_raw_edge(tex, xa, ya, edge_mem), target_raw_edge(tex, xb, ya, edge_mem),
                                                target_raw_edge(tex, xa, yb, edge_mem), target_raw_edge(tex, xb, yb, edge_mem)));
                t00 = unpack(c.x);
                t10 = unpack(c.y);
                t01 = unpack(c.z);
                t11 = unpack(c.w);
            } else if (in_atlas) {
                t00 = floor(textureLoad(atlas, a_at + vec2<i32>(i32(xa), i32(ya)), a_layer, 0) * 255.0 + vec4<f32>(0.5));
                t10 = floor(textureLoad(atlas, a_at + vec2<i32>(i32(xb), i32(ya)), a_layer, 0) * 255.0 + vec4<f32>(0.5));
                t01 = floor(textureLoad(atlas, a_at + vec2<i32>(i32(xa), i32(yb)), a_layer, 0) * 255.0 + vec4<f32>(0.5));
                t11 = floor(textureLoad(atlas, a_at + vec2<i32>(i32(xb), i32(yb)), a_layer, 0) * 255.0 + vec4<f32>(0.5));
            } else if (cached) {
                t00 = unpack(kept_word(dec, tw, xa, ya, kscaled));
                t10 = unpack(kept_word(dec, tw, xb, ya, kscaled));
                t01 = unpack(kept_word(dec, tw, xa, yb, kscaled));
                t11 = unpack(kept_word(dec, tw, xb, yb, kscaled));
            } else if (DIRECT) {
                let axa = axis_x(tex, xa);
                let axb = axis_x(tex, xb);
                let aya = axis_y(tex, ya);
                let ayb = axis_y(tex, yb);
                var r4 = vec4<u32>(raw_axes(tex, axa, aya), raw_axes(tex, axb, aya), raw_axes(tex, axa, ayb), raw_axes(tex, axb, ayb));
                if (TEX == 5u) {
                    r4 = vec4<u32>(raw_axes_pic(tex, axa, aya, in.w4), raw_axes_pic(tex, axb, aya, in.w4), raw_axes_pic(tex, axa, ayb, in.w4), raw_axes_pic(tex, axb, ayb, in.w4));
                }
                let c = convert4(tex, r4);
                t00 = unpack(c.x);
                t10 = unpack(c.y);
                t01 = unpack(c.z);
                t11 = unpack(c.w);
            } else {
                t00 = unpack(decoded[dec + (ya << tw) + xa]);
                t10 = unpack(decoded[dec + (ya << tw) + xb]);
                t01 = unpack(decoded[dec + (yb << tw) + xa]);
                t11 = unpack(decoded[dec + (yb << tw) + xb]);
            }
            let top = mix(t00, t10, fx);
            let bottom = mix(t01, t11, fx);
            t = floor(clamp(mix(top, bottom, fy) + vec4<f32>(0.5), vec4<f32>(0.0), vec4<f32>(255.0)));
        }
        let tr = i32(t.x);
        let tg = i32(t.y);
        let tb = i32(t.z);
        let ta = i32(t.w);
        let tcc = (flags & F_TCC) != 0u;
        switch ((modes >> 20u) & 3u) {
            case 0u {
                r = clamp((tr * r) >> 7u, 0, 255);
                g = clamp((tg * g) >> 7u, 0, 255);
                bl = clamp((tb * bl) >> 7u, 0, 255);
                if (tcc) {
                    a = clamp((ta * a) >> 7u, 0, 255);
                }
            }
            case 1u {
                r = tr;
                g = tg;
                bl = tb;
                if (tcc) {
                    a = ta;
                }
            }
            case 2u {
                r = clamp(((tr * r) >> 7u) + a, 0, 255);
                g = clamp(((tg * g) >> 7u) + a, 0, 255);
                bl = clamp(((tb * bl) >> 7u) + a, 0, 255);
                if (tcc) {
                    a = clamp(ta + a, 0, 255);
                }
            }
            default {
                r = clamp(((tr * r) >> 7u) + a, 0, 255);
                g = clamp(((tg * g) >> 7u) + a, 0, 255);
                bl = clamp(((tb * bl) >> 7u) + a, 0, 255);
                if (tcc) {
                    a = ta;
                }
            }
        }
        if (SCENE != 0u && from_target && in.spr != 0u) {  // after the texture function, as gs.wgsl plot()
            let at = vec2<i32>(in.pos.xy);
            let e = scene_enhance(tex, at.x / i32(n_sc), at.y / i32(n_sc), at.x, at.y, vec3<f32>(f32(r), f32(g), f32(bl)) / 255.0);
            let o = vec3<i32>(clamp(e * 255.0 + vec3<f32>(0.5), vec3<f32>(0.0), vec3<f32>(255.0)));
            r = o.x;
            g = o.y;
            bl = o.z;
        }
    }
    if ((flags & F_FGE) != 0u) {
        let f = i32(in.fog + 0.001);
        let fc = in.w2.x;
        r = (f * r + (255 - f) * i32(fc & 0xFFu)) >> 8u;
        g = (f * g + (255 - f) * i32((fc >> 8u) & 0xFFu)) >> 8u;
        bl = (f * bl + (255 - f) * i32((fc >> 16u) & 0xFFu)) >> 8u;
    }
    var keep_alpha = false;
    if (ATEST && (flags & F_ATE) != 0u) {
        let av = u32(a);
        let aref = in.w0.z;
        var ok = false;
        switch (modes & 7u) {
            case 0u {
                ok = false;
            }
            case 1u {
                ok = true;
            }
            case 2u {
                ok = av < aref;
            }
            case 3u {
                ok = av <= aref;
            }
            case 4u {
                ok = av == aref;
            }
            case 5u {
                ok = av >= aref;
            }
            case 6u {
                ok = av > aref;
            }
            default {
                ok = av != aref;
            }
        }
        // what a failed test does is the chip's AFAIL: 0 keep (nothing written), 1 frame only, 2 depth only, 3 colour only.
        // The first draw (colour) drops the pixel for 0 and 2; the depth-only draw drops it for everything but 2.
        let fail = (modes >> 4u) & 3u;
        if (!ok && fail == 3u) {
            keep_alpha = true;
        }
        if (!ok) {
            if (DEPTH_ONLY) {
                if (fail != 2u) {
                    discard;
                }
            } else if (ALPHA_ONLY) {
                if (fail != 1u) {
                    discard;
                }
            } else if (fail == 0u || (fail == 2u && (modes & 7u) != 0u)) {  // (a test that never passes with "depth only on failure" is one draw with the colour mask off: classify() in hwdraw.cpp, the depth must be written)
                discard;
            }
        }
    }
    var s: Shaded;
    var levels = vec3<f32>(f32(r & 255), f32(g & 255), f32(bl & 255));
    s.factor = f32(min(a, 128)) / 128.0;
    if (BMODE != 0u) {
        let cf = select(a, i32(in.w0.w), BFAC == 1u);  // the chip's factor, 0x80 = 1.0
        if (BMODE >= 2u) {
            // The forms Cs * C added to or taken from the target: the product is computed here as the chip does ((Cs * C) >> 7, taken from below or above) and the card only
            // adds it (its factors are one), so nothing is rounded by the card. A product over 255 saturates the same way in the card.
            let cs = vec3<i32>(r & 255, g & 255, bl & 255);
            let m = cs * cf + vec3<i32>(select(0, 127, BMODE >= 3u));
            levels = vec3<f32>(min(m >> vec3<u32>(7u), vec3<i32>(255)));
            if (BMODE == 4u) {  // (0 - Cs) * C + Cs: the source less its product, rounded as the chip's shift of a negative number (down)
                levels = vec3<f32>(clamp(cs - (m >> vec3<u32>(7u)), vec3<i32>(0), vec3<i32>(255)));
            }
        } else if (cf > 0) {
            // The card's blender takes the colour and the factor in 8 bits and rounds to nearest; the chip cuts down. The blend adds Cs * F (F = n / 255), so moving the colour
            // down by RND / F levels (a whole number: the card keeps no fraction of it) moves the result down by about RND, just under half a step.
            let n = floor(f32(min(cf, 128)) * 255.0 / 128.0 + 0.5);
            let fq = select(n, 255.0 - n, BINV) / 255.0;
            if (fq > 0.0) {
                levels = clamp(floor(levels - RND / fq + 0.5), vec3<f32>(0.0), vec3<f32>(255.0));
            }
        }
    }
    s.rgb = levels / 255.0;
    s.alpha = f32((a & 255) | select(0, 128, (flags & F_FBA) != 0u)) / 255.0;  // FBA forces the stored alpha's top bit
    s.awrite = select(1.0, 0.0, keep_alpha);
    return s;
}

// AMASK: the alpha the shape writes, with the bits the frame mask keeps taken from the target as it was before the batch (its shadow copy; the
// batch never writes those bits, so a shape drawn over another in the same batch reads the right ones)
fn amask_merge(in: VOut, a: f32) -> f32 {
    let keep = in.w3.w;
    if (keep == 0u) {
        return a;
    }
    let old = u32(textureLoad(src_tex, vec2<i32>(in.pos.xy), 0).a * 255.0 + 0.5);
    let now = u32(clamp(a, 0.0, 1.0) * 255.0 + 0.5);
    return f32((old & keep) | (now & ~keep & 255u)) / 255.0;
}

@fragment
fn fs(in: VOut) -> @location(0) vec4<f32> {
    if (PROBE == 5u) {  // measuring aid (wrong picture): no shading at all, what is left is rasterizing, depth, blending and the passes
        return vec4<f32>(0.5, 0.5, 0.5, 0.5);
    }
    // the output alpha: the card's blend factor when the draw blends with the shape's alpha (the chip counts 0x80 as 1.0), else the alpha itself
    let s = shade(in);
    var out_a = s.alpha;
    if ((in.w3.x & 1u) != 0u && !ALPHA_ONLY) {
        out_a = s.factor;
    }
    if (AMASK) {
        out_a = amask_merge(in, out_a);
    }
    return vec4<f32>(s.rgb, out_a);
}

//DUAL_BEGIN
// Dual-source blending: output 0 is colour and the RAW alpha, output 1 is the card's blend factor in its three colour channels and the
// "alpha is written" factor in its alpha channel (1 = new alpha, 0 = keep the old one: a pixel that failed an alpha test whose failure mode keeps the alpha).
// The pipeline blends colour with Src1 / OneMinusSrc1 and alpha with Src1Alpha / OneMinusSrc1Alpha, so one draw does what the fallback needs two for.
struct DualOut {
    @location(0) @blend_src(0) c: vec4<f32>,
    @location(0) @blend_src(1) f: vec4<f32>,
}

@fragment
fn fs_dual(in: VOut) -> DualOut {
    if (PROBE == 5u) {
        var p: DualOut;
        p.c = vec4<f32>(0.5);
        p.f = vec4<f32>(0.5, 0.5, 0.5, 1.0);
        return p;
    }
    let s = shade(in);
    var o: DualOut;
    o.c = vec4<f32>(s.rgb, s.alpha);
    o.f = vec4<f32>(s.factor, s.factor, s.factor, s.awrite);
    if (AMASK) {
        o.c.a = amask_merge(in, s.alpha);
        o.f.w = 1.0;
    }
    return o;
}
//DUAL_END

// ---- the depth of a target loaded from graphics memory. A depth texture cannot be written by a compute shader, so a full-screen
// triangle (cut to the wanted rectangle by the scissor) writes the depth the chip's memory holds, 24 bits as the card's float (exact: 24 bits fit in a float).
// The format words of the depth buffer (base, pages per row, table, bits, mask) are in the setup record whose number is in view.z (a float, exact below 2^24).
@vertex
fn vs_full(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    let p = vec2<f32>(f32((i << 1u) & 2u), f32(i & 2u));
    return vec4<f32>(p * 2.0 - vec2<f32>(1.0, 1.0), 0.0, 1.0);
}

@fragment
fn fs_load_z(@builtin(position) pos: vec4<f32>) -> @builtin(frag_depth) f32 {
    let b = u32(view.z + 0.5) * STRIDE;
    var t: Tex;
    t.tf = Fmt(setups[b + 35u], setups[b + 36u], setups[b + 37u], setups[b + 38u], setups[b + 39u]);
    let sc = hscale();
    let px = u32(pos.x);
    let py = u32(pos.y);
    let raw = raw_axes_k(t, axis_x(t, px / sc), axis_y(t, py / sc), (py % sc) * sc + px % sc);
    return f32(raw & 0xFFFFFFu) / 16777216.0;
}

// ---- the stencil of a box (hw.cpp, LOp::Stencil): fs_stencil_all reaches every pixel (the pipeline writes 0), fs_stencil_top_bit only those whose
// alpha in the copy of the box (src_tex, the same size as the target) has its top bit (the pipeline writes 1). No colour output.
@fragment
fn fs_stencil_all(@builtin(position) pos: vec4<f32>) {
}

@fragment
fn fs_stencil_top_bit(@builtin(position) pos: vec4<f32>) {
    let a = textureLoad(src_tex, vec2<i32>(pos.xy), 0).a;
    if (a < 0.5) {  // 0x80 / 255 is 0.502, 0x7F / 255 is 0.498
        discard;
    }
}
