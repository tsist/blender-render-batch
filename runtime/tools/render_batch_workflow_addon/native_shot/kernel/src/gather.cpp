// Fixed-layout v006 stream, packed straight into the persistent vertex arrays.
#include <cmath>
#include <cstdint>
#include <intrin.h>
#include <cstring>

// Full-frame transport integrity, four independent CRC32C lanes. The last lane
// also covers any trailing bytes. Optionally publish while the frame is hot.
extern "C" __declspec(dllexport)
int crc_copy(const unsigned char* src,unsigned char* dest,size_t size,unsigned* out){
    int cpu[4];
    __cpuid(cpu,1);
    if(!(cpu[2]&(1<<20)))return 1;
    uint64_t a=~0u,b=~0u,c=~0u,d=~0u;
    size_t i=0;
    for(;i+32<=size;i+=32){
        uint64_t v[4];
        memcpy(v,src+i,32);
        a=_mm_crc32_u64(a,v[0]); b=_mm_crc32_u64(b,v[1]);
        c=_mm_crc32_u64(c,v[2]); d=_mm_crc32_u64(d,v[3]);
        if(dest)memcpy(dest+i,v,32);
    }
    for(;i<size;i++){
        d=_mm_crc32_u8(unsigned(d),src[i]);
        if(dest)dest[i]=src[i];
    }
    out[0]=~unsigned(a);out[1]=~unsigned(b);out[2]=~unsigned(c);out[3]=~unsigned(d);
    return 0;
}
extern "C" __declspec(dllexport)
int gather(int count,int nv,int nl,const int* index,const float* pos,const float* ns,
           const float* m,const float* f,float* dest) {
    for (int i=0;i<count;i++,dest+=10,index+=2) {
        if(unsigned(index[0])>=unsigned(nv)||unsigned(index[1])>=unsigned(nl))return 1;
        const float* p=pos+3*index[0];
        const float* n=ns+3*index[1];
        float x=p[0],y=p[1],z=p[2];
        if(!std::isfinite(x+y+z+n[0]+n[1]+n[2]))return 2;
        for(int j=0;j<3;j++){
            const float* q=m+4*j;
            dest[j]=q[0]*x+q[1]*y+q[2]*z+q[3];
        }
        if(dest[9]==1.f){
            for(int j=0;j<2;j++){
                const float* q=f+4*j;
                dest[3+j]=q[0]*dest[0]+q[1]*dest[1]+q[2]*dest[2]+q[3];
            }
            dest[5]=2.f;
        }else{
            for(int j=0;j<3;j++){
                const float* q=m+12+3*j;
                dest[3+j]=q[0]*n[0]+q[1]*n[1]+q[2]*n[2];
            }
        }
    }
    return 0;
}
