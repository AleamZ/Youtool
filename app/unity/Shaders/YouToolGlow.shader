// Light that adds to the picture: sun shafts (uv across and down), bubbles and floating dust.
Shader "YouTool/Glow"
{
    Properties { _Color ("Color", Color) = (1,1,1,1) _Kind ("0 shaft, 1 bubble, 2 dust", Float) = 0 }
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" }
        Pass
        {
            Blend One One
            Cull Off ZWrite Off
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 3.0
            #include "UnityCG.cginc"
            fixed4 _Color;
            float _Kind;
            struct v2f { float4 pos : SV_POSITION; float2 uv : TEXCOORD0; float dist : TEXCOORD1; };
            v2f vert (appdata_base v) { v2f o; o.pos = UnityObjectToClipPos(v.vertex); o.uv = v.texcoord.xy; o.dist = -UnityObjectToViewPos(v.vertex.xyz).z; return o; }
            fixed4 frag (v2f i) : SV_Target
            {
                float2 d = i.uv * 2 - 1;
                float r = length(d), a;
                if (_Kind < .5) a = pow(saturate(1 - abs(d.x)), 1.8) * smoothstep(0, .45, i.uv.y) * (1 - smoothstep(.85, 1, i.uv.y));
                else if (_Kind < 1.5) a = smoothstep(.62, .93, r) * (1 - smoothstep(.93, 1, r)) * .8 + .9 * (1 - smoothstep(.05, .2, length(d - float2(-.35, .4))));
                else a = pow(saturate(1 - r), 2);
                a *= saturate((i.dist - .6) / 1.5);  // không lóa sát ống kính
                return fixed4(_Color.rgb * _Color.a * a, 1);
            }
            ENDCG
        }
    }
}
