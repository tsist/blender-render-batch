#version 450
layout(push_constant) uniform ShadowPush {
    mat4 lightVP;
    float casterMask;
} pc;
layout(location=0) in vec3 position;
layout(location=2) in float category;

void main() {
    // Attribute 2 comes from byte 36 of the existing 40-byte vertex.
    // The input contract requires identical categories on all three corners.
    uint part = uint(clamp(round(category), 1., 255.));
    bool includePart = part < 24u && (uint(pc.casterMask) & (1u << part)) != 0u;
    gl_Position = includePart ? pc.lightVP * vec4(position, 1.) : vec4(2., 2., 2., 1.);
}
