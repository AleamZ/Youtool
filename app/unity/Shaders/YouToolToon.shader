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
        _Lid ("Lid", Range(0,1)) = 0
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
            float4 _EyeA, _EyeB;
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

            // mí mắt khép từ trên xuống, có viền mi
            float3 Lid (float3 c, float4 eye, float3 rest)
            {
                if (eye.z <= 0 || _Lid <= 0 || rest.z < _EyeZ) return c;
                float2 d = (rest.xy - eye.xy) / eye.zw;
                float inside = 1 - smoothstep(.95, 1.12, length(d));
                float edge = 1.05 - 2.1 * _Lid;
                c = lerp(c, _Skin.rgb, inside * smoothstep(edge - .06, edge + .06, d.y));
                return lerp(c, _Skin.rgb * float3(.3, .2, .22), inside * (1 - smoothstep(.07, .17, abs(d.y - edge))));
            }

            fixed4 frag (v2f i, fixed face : VFACE) : SV_Target
            {
                float3 n = normalize(i.n) * (face > 0 ? 1 : -1), view = normalize(_WorldSpaceCameraPos - i.w);
                float3 c = tex2D(_MainTex, i.uv).rgb * _Color.rgb;
                c = Lid(Lid(c, _EyeA, i.rest), _EyeB, i.rest);
                float nl = dot(n, normalize(_WorldSpaceLightPos0.xyz)), shadow = SHADOW_ATTENUATION(i);
                float lit = smoothstep(0, 1, (min(nl, shadow * 1.6 - .6) + .38) / 1.38);
                float3 around = lerp(unity_AmbientGround.rgb, unity_AmbientSky.rgb, n.y * .5 + .5);
                float3 col = c * lerp(_Shade.rgb * (.45 + around * .7), _LightColor0.rgb * 1.06, lit);
                col += c * Caustic(i.w) * saturate(n.y * .7 + .3) * lit;
                col += _Rim.rgb * _Rim.a * pow(1 - saturate(dot(n, view)), 3.2) * (.35 + .65 * saturate(n.y * .5 + .6));
                UNITY_APPLY_FOG(i.fogCoord, col);
                return fixed4(col, 1);
            }
            ENDCG
        }
    }
    Fallback "VertexLit"
}
