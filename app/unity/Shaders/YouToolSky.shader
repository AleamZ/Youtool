// The far background: a dome from horizon colour to top colour.
Shader "YouTool/Sky"
{
    Properties { _Color ("Horizon", Color) = (.2,.6,.8,1) _Top ("Top", Color) = (.6,.9,1,1) }
    SubShader
    {
        Tags { "RenderType"="Background" "Queue"="Background" }
        Pass
        {
            Cull Off ZWrite Off
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"
            fixed4 _Color, _Top;
            struct v2f { float4 pos : SV_POSITION; float3 d : TEXCOORD0; };
            v2f vert (appdata_base v) { v2f o; o.pos = UnityObjectToClipPos(v.vertex); o.d = v.vertex.xyz; return o; }
            fixed4 frag (v2f i) : SV_Target { return lerp(_Color, _Top, smoothstep(.02, .75, normalize(i.d).y)); }
            ENDCG
        }
    }
}
