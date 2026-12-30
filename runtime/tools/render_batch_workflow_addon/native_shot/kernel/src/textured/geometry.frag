#version 450
layout(location=0) in vec3 N;
layout(location=1) in vec3 srgb;
layout(location=2) flat in float category;
layout(location=3) flat in uint sampleIndex;
layout(location=0) out vec4 albedo;
layout(location=1) out vec4 normalDepth;
layout(set=0,binding=3,std430) readonly buffer Textures { uint words[]; } tex;

vec4 linearTexel(ivec2 p, int width, uint base) {
    vec4 c = unpackUnorm4x8(tex.words[base + uint(p.x + p.y * width)]);
    vec3 rgb = mix(c.rgb / 12.92, pow((c.rgb + .055) / 1.055, vec3(2.4)),
                   greaterThan(c.rgb, vec3(.04045)));
    return vec4(rgb, c.a);
}

vec4 lookup(vec2 uv, uint id) {
    uint start = 1u + 3u * (id - 1u), base = tex.words[start];
    ivec2 size = ivec2(tex.words[start+1u], tex.words[start+2u]);
    vec2 q = fract(uv) * vec2(size) - .5, f = fract(q);
    ivec2 p = ivec2(floor(q)), s = p + 1;
    // REPEAT requires the opposite neighbours even at the half-texel seam.
    p = mix(p, size-1, lessThan(p, ivec2(0)));
    s = mix(s, ivec2(0), greaterThanEqual(s, size));
    vec4 a = linearTexel(p, size.x, base);
    vec4 b = linearTexel(ivec2(s.x, p.y), size.x, base);
    vec4 c = linearTexel(ivec2(p.x, s.y), size.x, base);
    vec4 d = linearTexel(s, size.x, base);
    vec4 rgba = mix(mix(a,b,f.x), mix(c,d,f.x), f.y);
    rgba.rgb = mix(rgba.rgb * 12.92, 1.055 * pow(rgba.rgb, vec3(1./2.4)) - .055,
                   greaterThan(rgba.rgb, vec3(.0031308)));
    return rgba;
}

// Each material gets its own digital permutation of the same 32 strata.
// Triangular masks keep every 2^k prefix stratified. The high rank bit
// uses distinct parity masks for any 16 consecutive IDs: two half-alpha
// layers then overlap in exactly eight samples, not zero or sixteen.
float threshold(uint id) {
    uint i = sampleIndex;
    uint rank = uint(bitCount(i & (1u  | ((id & 15u) << 1)))) & 1u;
    rank = 2u*rank + (uint(bitCount(i & (2u | ((id*12u ^ (id>>1)) & 28u)))) & 1u);
    rank = 2u*rank + (uint(bitCount(i & (4u | ((id*24u ^ (id>>2)) & 24u)))) & 1u);
    rank = 2u*rank + (uint(bitCount(i & (8u | ((id*16u ^ (id>>3)) & 16u)))) & 1u);
    rank = 2u*rank + (i>>4);
    // No time, camera, screen coordinates, request IDs or frame-dependent seed.
    rank ^= (id * 0x9e3779b9u) >> 27;
    return (float(rank) + .5) / 32.;
}

void main() {
    vec3 rgb = srgb;
    vec3 normal = N;
    if(srgb.b < 0.) {
        uint id = uint(round(-srgb.b));
        uint count = tex.words[0];
        if(id == 0u || id > count) {
            rgb = vec3(1., 0., 1.);
        } else {
            uint flag = tex.words[3u*count + id], mode = flag & 3u;
            if(!gl_FrontFacing) {
                if((flag & 4u) == 0u) discard;
                normal = -N;
            }
            vec4 c = lookup(srgb.xy, id);
            if(mode == 1u && c.a < .5) discard;
            if(mode == 2u && c.a < threshold(id)) discard;
            rgb = c.rgb;
        }
    }
    // Preserve the reciprocal-w split used by the lighting pass.
    uint word = floatBitsToUint(gl_FragCoord.w);
    float high = uintBitsToFloat(word & 0xffffe000u);
    uint extra = word & 8191u;
    albedo = vec4(rgb, (round(category) + float((extra>>10u)*32u)) / 255.);
    normalDepth = vec4(normal * inversesqrt(max(dot(normal,normal), 1e-16)), high);
}
