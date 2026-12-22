// One quad = one 2x2 colour cell: x = green 0, y = red, z = blue, w = green 1
const int W = 2088, H = 1438, QW = 1044, QH = 719, OW = 1920, OH = 1080;
const int TW = 33, TH = 23, FW = 66, FH = 45;  // coarse (32 quads) and fine (16 quads) motion tiles
const int CW = 261, CH = 179;                  // quarter-size luma
const int LW = 261, LH = 179;                  // local tone grid, one cell = 8 pixels
const int SW = 64, SH = 36;                    // statistics tiles
layout(std430, binding = 0) readonly buffer Pb {
    float s, na, nb, hs;      // scene scale, noise a and b (in sensor units), history valid
    float b0, b1, b2, b3;     // black levels
    float wr, wb, key, nmax;  // white balance, display gain, longest merge
    float m00, m01, m02, vivid;
    float m10, m11, m12, local;
    float m20, m21, m22, sharp;
    float denoise, chroma, target, frame;
    float dmix, r1, r2, r3;
}
p;
layout(std430, binding = 1) readonly buffer B1 { uint inp[]; };
layout(std430, binding = 2) buffer B2 { vec4 cur[]; };
layout(std430, binding = 3) readonly buffer B3 { vec4 h0[]; };
layout(std430, binding = 4) buffer B4 { vec4 h1[]; };
layout(std430, binding = 5) readonly buffer B5 { float n0[]; };
layout(std430, binding = 6) buffer B6 { float n1[]; };
layout(std430, binding = 7) buffer B7 { float pyr[]; };
layout(std430, binding = 8) buffer B8 { ivec2 mv[]; };
layout(std430, binding = 9) buffer B9 { float green[]; };
layout(std430, binding = 10) buffer B10 { vec4 A[]; };
layout(std430, binding = 11) buffer B11 { vec4 B[]; };
layout(std430, binding = 12) buffer B12 { vec4 low[]; };
layout(std430, binding = 13) buffer B13 { vec4 rgb[]; };
layout(std430, binding = 14) writeonly buffer B14 { uint yuyv[]; };
layout(std430, binding = 15) buffer B15 { vec4 st[]; };
layout(std430, binding = 16) readonly buffer B16 {
    vec4 dark[];
};  // this sensor's fixed pattern at gain 1, then at gain 4
layout(std430, binding = 17) buffer B17 { vec4 acc[]; };
layout(push_constant) uniform Pc { int step; }
pc;
int qi(ivec2 q) {
    q = clamp(q, ivec2(0), ivec2(QW - 1, QH - 1));
    return q.y * QW + q.x;
}
int fi(ivec2 q) {
    q = clamp(q, ivec2(0), ivec2(W - 1, H - 1));
    return q.y * W + q.x;
}
float qy(vec4 v) { return dot(v, vec4(.25)); }
vec4 qvar(vec4 e) {
    return p.s * (p.na * max(e, vec4(0)) + vec4(p.s * p.nb));
}  // expected noise of one frame, scene units
