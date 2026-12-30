#version 450
layout(push_constant) uniform PC {
    mat4 vp;
    vec4 key, fill, art, view;
} pc;
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec4 paint;
layout(location=0) out vec3 N;
layout(location=1) out vec3 srgb;
layout(location=2) flat out float category;
layout(location=3) flat out uint sampleIndex;
void main() {
    gl_Position = pc.vp * vec4(position, 1.);
    N = normal;
    srgb = paint.rgb;
    category = paint.a;
    sampleIndex = uint(gl_InstanceIndex);
}
