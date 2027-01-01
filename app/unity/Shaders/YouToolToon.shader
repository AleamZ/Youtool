// Soft cartoon look for characters and sets: warm light, lilac shade, pale rim, water light from above, painted eyelids.
Shader "YouTool/Toon"
{
    Properties
    {
        _MainTex ("Picture", 2D) = "white" {}
        _Color ("Color", Color) = (1,1,1,1)
        _Shade ("Shade", Color) = (.66,.6,.78,1)
        _Rim ("Rim", Color) = (.75,.95,1,.34)
        _Skin ("Skin", Color) = (1,.8,.7,1)
        _EyeA ("Eye x y rx ry", Vector) = (0,0,0,0)
        _EyeB ("Eye x y rx ry", Vector) = (0,0,0,0)
        _EyeZ ("Front of head", Float) = 0
        _Lid ("Lid", Range(-1,1)) = 0
        _Face ("Face middle and size", Vector) = (0,0,0,0)
        _Front ("Where the face looks", Vector) = (0,0,1,0)
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" }
        Pass
        {
            Tags { "LightMode"="ForwardBase" }
            Cull Off
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fwdbase
            #pragma multi_compile_fog
            #pragma target 3.0
            #include "UnityCG.cginc"
            #include "AutoLight.cginc"
            #include "YouToolSea.cginc"
            sampler2D _MainTex;
            fixed4 _Color, _Shade, _Rim, _Skin, _LightColor0;
            float4 _EyeA, _EyeB, _Face, _Front;
            float _EyeZ, _Lid;
            struct appdata { float4 vertex : POSITION; float3 normal : NORMAL; float2 uv : TEXCOORD0; float3 rest : TEXCOORD1; };
            struct v2f { float4 pos : SV_POSITION; float2 uv : TEXCOORD0; float3 n : TEXCOORD1; float3 w : TEXCOORD2; float3 rest : TEXCOORD3; SHADOW_COORDS(4) UNITY_FOG_COORDS(5) };

            v2f vert (appdata v)
            {
                v2f o;
                UNITY_INITIALIZE_OUTPUT(v2f, o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = v.uv;
                o.n = UnityObjectToWorldNormal(v.normal);
                o.w = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.rest = v.rest;
                TRANSFER_SHADOW(o)
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            // mí trên khép xuống, mí dưới nhích lên gặp nó, có viền mi; số âm là mắt cười cong lên
            float3 Lid (float3 c, float4 eye, float3 rest)
            {
                if (eye.z <= 0 || _Lid == 0 || rest.z < _EyeZ) return c;
                float2 d = (rest.xy - eye.xy) / eye.zw;
                float inside = 1 - smoothstep(.95, 1.12, length(d));
                float shut = abs(_Lid), x2 = min(d.x * d.x, 1.2);
                float2 last = _Lid < 0 ? float2(.2, -.6) : float2(-.5, .35);  // chỗ hai mí gặp nhau và độ cong
                float edge = lerp(1.15, last.x, shut) + lerp(-.6, last.y, shut) * x2;
                float low = lerp(-1.3, last.x, smoothstep(.55, 1, shut)) + lerp(.6, last.y, shut) * x2;
                c = lerp(c, _Skin.rgb, inside * max(smoothstep(edge - .06, edge + .06, d.y), 1 - smoothstep(low - .06, low + .06, d.y)));
                float thick = .13 * (1 - .6 * x2 / 1.2);
                return lerp(c, _Skin.rgb * float3(.3, .2, .22), inside * smoothstep(.05, .25, shut) * (1 - smoothstep(thick * .5, thick, abs(d.y - edge))));
            }

            fixed4 frag (v2f i, fixed face : VFACE) : SV_Target
            {
                float3 n = normalize(i.n) * (face > 0 ? 1 : -1), view = normalize(_WorldSpaceCameraPos - i.w);
                float3 c = tex2D(_MainTex, i.uv).rgb * _Color.rgb;
                c = Lid(Lid(c, _EyeA, i.rest), _EyeB, i.rest);
                // da mặt tô bóng như mặt cầu nhẵn: nét đắp nổi quanh mắt, miệng không hằn lên khi chớp mắt hay cười
                float face01 = 0;
                if (_Face.z > 0 && i.rest.z > _EyeZ)
                {
                    float2 q = (i.rest.xy - _Face.xy) / _Face.z;
                    face01 = (1 - smoothstep(.75, 1.05, length(q))) * (1 - smoothstep(.12, .35, distance(c, _Skin.rgb)));
                    float3 side = normalize(cross(float3(0, 1, 0), _Front.xyz));
                    n = normalize(lerp(n, normalize(_Front.xyz + side * q.x * .8 + float3(0, q.y * .6, 0)), face01 * .9));
                }
                c = saturate(lerp(dot(c, float3(.3, .59, .11)).xxx, c, 1.18));  // nước và bóng làm màu nhạt đi, bù lại một chút
                float nl = dot(n, normalize(_WorldSpaceLightPos0.xyz)), shadow = SHADOW_ATTENUATION(i);
                shadow = lerp(shadow, 1, face01 * .55);  // bóng tóc đổ lên mặt chỉ nhẹ thôi
                float lit = smoothstep(0, 1, (min(nl, shadow * 1.6 - .6) + .38) / 1.38);
                float3 around = lerp(unity_AmbientGround.rgb, unity_AmbientSky.rgb, n.y * .5 + .5);
                float3 col = c * lerp(_Shade.rgb * (.45 + around * .7), _LightColor0.rgb * 1.06, lit);
                col += c * Caustic(i.w) * saturate(n.y * .7 + .3) * lit;
                col += _Rim.rgb * _Rim.a * (1 - face01) * pow(1 - saturate(dot(n, view)), 3.2) * (.35 + .65 * saturate(n.y * .5 + .6));
                UNITY_APPLY_FOG(i.fogCoord, col);
                return fixed4(col, 1);
            }
            ENDCG
        }
    }
    Fallback "VertexLit"
}
