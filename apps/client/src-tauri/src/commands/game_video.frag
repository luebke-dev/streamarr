#extension GL_OES_EGL_image_external : require
precision highp float;
varying vec2 uv;
uniform highp samplerExternalOES frame;
uniform int transfer;

// External textures already include YCbCr conversion. Work in linear light
// before mapping BT.2020 to the SDR canvas. Leave the SDR fast path alone.
vec3 pqNits(vec3 signal) {
    vec3 n = pow(signal, vec3(32.0 / 2523.0));
    vec3 base = max(n - 3424.0 / 4096.0, 0.0) / (2413.0 / 128.0 - 2392.0 / 128.0 * n);
    return 10000.0 * pow(base, vec3(16384.0 / 2610.0));
}
vec3 hlgNits(vec3 signal) {
    vec3 scene = mix(signal * signal / 3.0,
        (exp((signal - 0.55991073) / 0.17883277) + 0.28466892) / 12.0, step(0.5, signal));
    return scene * 1000.0 * pow(dot(scene, vec3(0.2627,0.6780,0.0593)), 0.2);
}
void main() {
    vec3 color = texture2D(frame,uv).rgb;
    if (transfer != 0) {
        color = clamp(color,0.0,1.0);
        vec3 nits = transfer == 1 ? pqNits(color) : hlgNits(color);
        vec3 rgb = max(mat3(1.6605,-0.1246,-0.0182, -0.5876,1.1329,-0.1006,
                             -0.0728,-0.0083,1.1187) * nits,0.0);
        float peak = max(rgb.r,max(rgb.g,rgb.b));
        vec3 linear = rgb / (peak + 100.0);
        color = mix(linear * 12.92,1.055 * pow(linear,vec3(1.0/2.4)) - 0.055, step(0.0031308,linear));
    }
    gl_FragColor = vec4(color,1.0);
}
