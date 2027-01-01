#ifndef YOUTOOL_SEA
#define YOUTOOL_SEA
float4 _YTSea;  // giây, độ mạnh vân nắng, chưa dùng, chưa dùng

// Vân nắng dưới nước: mạng đường sáng trôi chậm
float Web (float2 p, float t)
{
    p += .55 * sin(p.yx * 1.3 + t * .7) + .3 * sin(p.yx * 2.7 - t * 1.1);
    float a = sin(p.x * 1.7 + t) + sin(dot(p, float2(-.85, 1.47)) - t * .8) + sin(dot(p, float2(-.85, -1.47)) + t * .6);
    return pow(saturate(1 - abs(a) * .6), 4);
}

float3 Caustic (float3 w)
{
    if (_YTSea.y <= 0) return 0;
    float a = Web(w.xz * 1.5 + w.y * .3, _YTSea.x) * .55 + Web(w.xz * 2.7 + 7 - w.y * .2, _YTSea.x * 1.3) * .45;
    return float3(1, .97, .88) * a * _YTSea.y;
}
#endif
