// Sand or grass with soft ripples, shadows and water light.
Shader "YouTool/Ground"
{
    Properties { _Color ("Color", Color) = (1,.93,.8,1) _Dark ("Dark", Color) = (.8,.75,.8,1) }
    SubShader
    {
        Tags { "RenderType"="Opaque" }
        Pass
        {
            Tags { "LightMode"="ForwardBase" }
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fwdbase
            #pragma multi_compile_fog
            #pragma target 3.0
            #include "UnityCG.cginc"
            #include "AutoLight.cginc"
            #include "YouToolSea.cginc"
            fixed4 _Color, _Dark, _LightColor0;
            float4 _YTFeet[8];
            struct v2f { float4 pos : SV_POSITION; float3 n : TEXCOORD0; float3 w : TEXCOORD1; SHADOW_COORDS(2) UNITY_FOG_COORDS(3) };
            v2f vert (appdata_base v)
            {
                v2f o;
                UNITY_INITIALIZE_OUTPUT(v2f, o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.n = UnityObjectToWorldNormal(v.normal);
                o.w = mul(unity_ObjectToWorld, v.vertex).xyz;
                TRANSFER_SHADOW(o)
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }
            fixed4 frag (v2f i) : SV_Target
            {
                float2 p = i.w.xz;
                float far = saturate(1 - length(_WorldSpaceCameraPos - i.w) / 40);  // gợn nhỏ ở xa chỉ gây nhấp nháy
                float ripple = sin(p.y * 7 + sin(p.x * 1.1) * 1.6 + sin(p.x * .37 + p.y * .6) * 2) * .5 + .5;
                float patches = sin(p.x * .31 + sin(p.y * .23) * 2) * sin(p.y * .27 + 1) * .5 + .5;
                float3 c = lerp(_Dark.rgb, _Color.rgb, saturate(.5 + .35 * patches + .5 * (ripple - .5) * far));
                float lit = saturate(dot(normalize(i.n), normalize(_WorldSpaceLightPos0.xyz)) * 1.3) * lerp(.45, 1, SHADOW_ATTENUATION(i));
                float3 col = c * (lerp(_Dark.rgb * .9, _LightColor0.rgb * .94, lit) + Caustic(i.w) * far);
                for (int k = 0; k < 8; k++)
                {
                    float2 off = (p - _YTFeet[k].xy) / max(.01, _YTFeet[k].z);
                    col *= 1 - _YTFeet[k].w * exp(-dot(off, off) * 2.2);
                }
                UNITY_APPLY_FOG(i.fogCoord, col);
                return fixed4(col, 1);
            }
            ENDCG
        }
    }
    Fallback "VertexLit"
}
