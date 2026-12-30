#version 450
#extension GL_GOOGLE_include_directive : require
#include "grade.glsl"
layout(set=0,binding=9,std430) readonly buffer Dye { vec4 data[128]; } dye;
bool enabled(uint i){return i>=1 && i<=3 && dye.data[2*i-1].w>0.;}
layout(location=0) in vec3 N;
layout(location=1) in vec3 srgb;
layout(location=2) flat in float category;
layout(location=0) out vec4 albedo;
layout(location=1) out vec4 normalDepth;
layout(set=0,binding=3,std430) readonly buffer Textures { uint words[]; } tex;
vec4 paintAt(ivec2 p, ivec2 size, uint offset) {
    p=clamp(p,ivec2(0),size-1);
    return unpackUnorm4x8(tex.words[offset+uint(p.x+p.y*size.x)]);
}
vec4 lookup(vec2 uv,uint id){
    if(id==0 || id>tex.words[0])return vec4(1.,0.,1.,0.);
    uint start=1+3*(id-1), base=tex.words[start];
    ivec2 sz=ivec2(tex.words[start+1],tex.words[start+2]);
    vec2 q=fract(uv)*vec2(sz)-.5, f=fract(q);
    ivec2 p=ivec2(floor(q));
    vec4 a=paintAt(p,sz,base),b=paintAt(p+ivec2(1,0),sz,base);
    vec4 c=paintAt(p+ivec2(0,1),sz,base),d=paintAt(p+1,sz,base);
    bool author=enabled(id);
    vec3 color=mix(mix(a,b,f.x),mix(c,d,f.x),f.y).rgb;
    if(author){
        vec3 l=mix(mix(decodeRGB(a.rgb),decodeRGB(b.rgb),f.x),
                   mix(decodeRGB(c.rgb),decodeRGB(d.rgb),f.x),f.y);
        color=encodeRGB(grade(l,dye.data[2*id-2],dye.data[2*id-1].rgb));
    }
    if(id==1||id==2){
        vec4 bits=round(vec4(a.a,b.a,c.a,d.a)*255.);
        vec4 weight=vec4(1.-f.x,f.x,1.-f.x,f.x)*vec4(1.-f.y,1.-f.y,f.y,f.y);
        float fixedShade=dot(floor(bits/16.),weight)/15.;
        float streak=dot(mod(bits,16.),weight)/15.;
        if(!author)color=color*vec3(.994,.938,.963)-vec3(.022,.056,.023);
        color*=mix(vec3(1.),vec3(.876,.675,.83),fixedShade);
        return vec4(mix(color,vec3(1.,.978,1.),streak),1.);
    }
    return vec4(color,1.);
}
void main() {
    vec3 rgb=srgb;
    if(srgb.b<0.)rgb=lookup(srgb.xy,uint(round(-srgb.b))).rgb;
    // Truncate to an exact normal FP16 high part. Keep three more mantissa
    // bits for all surfaces, and 120 steps for the designed facial shadow.
    uint word=floatBitsToUint(gl_FragCoord.w);
    float high=uintBitsToFloat(word&0xffffe000u);
    uint extra=word&8191u;
    if(category==1. && N.z>1.5) {
        vec2 uv=clamp(N.xy,.001,.999);
        float left=lookup(uv,7).r, right=lookup(vec2(1.-uv.x,uv.y),7).r;
        vec2 vertical=lookup(uv,8).rg;
        normalDepth=vec4(left,right,2.+vertical.x-vertical.y*.35,gl_FragCoord.w);
        normalDepth.w=high;
        uint step=(extra*120u)>>13u;
        float code=float(17u+(step%15u)+32u*(step/15u));
        albedo=vec4(rgb,code/255.);
        return;
    }
    if(category==15. && srgb.z < -5.5)rgb*=vec3(.85,.69,.72);
    if(category==2. && srgb.z > -3.5 && !(srgb.z<0. && uint(round(-srgb.z))==3u && enabled(3u)))rgb=clamp((rgb-.55)*1.09+vec3(.50,.56,.565),0.,1.);
    albedo = vec4(rgb, (round(category)+float((extra>>10u)*32u)) / 255.0);
    normalDepth = vec4(N * inversesqrt(max(dot(N, N), 1e-16)), high);
}
