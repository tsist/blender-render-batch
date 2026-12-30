// Mutually inverse transfer curves. Interpolate linear colour, never packed mask bits.
vec3 decodeRGB(vec3 v){
    return mix(pow((v+.055)/1.055,vec3(2.4)),v/12.92,lessThanEqual(v,vec3(.04045)));
}
vec3 encodeRGB(vec3 v){
    return mix(1.055*pow(v,vec3(1./2.4))-.055,v*12.92,lessThanEqual(v,vec3(.0031308)));
}
vec3 grade(vec3 rgb,vec4 ctl,vec3 tint){
    vec3 c=clamp(pow(max(vec3(1e-6),rgb),vec3(ctl.w)),0.,1.);
    float v=max(max(c.r,c.g),c.b);
    float delta=v-min(min(c.r,c.g),c.b);
    float h=0.;
    if(delta>0.){
        float k=(v==c.r)?(c.g-c.b)/delta:((v==c.g)?2.+(c.b-c.r)/delta:4.+(c.r-c.g)/delta);
        h=k/6.;
    }
    vec3 ramp=abs(fract(vec3(h+ctl.x)+vec3(0.,2./3.,1./3.))*6.-3.);
    float s=v>0.?clamp(delta/v*ctl.y,0.,1.):0.;
    vec3 shifted=clamp(v*ctl.z,0.,1.)*mix(vec3(1.),clamp(ramp-1.,0.,1.),s);
    return clamp(shifted*tint,0.,1.);
}
