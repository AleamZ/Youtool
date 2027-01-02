// A scene where a product's own 3D characters act: set, light, water, actors and camera. All positions come from YouTool.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class YouToolStage
{
    [Serializable] public class Actor { public string mesh, body; public float height, waist, neck, neckX, head; public float[] eyes, mouth, f; }
    [Serializable] public class Prop { public string mesh; public float x, y, z, yaw, size; }
    [Serializable] public class Look { public string place, sky, top, sun, shade, ambientTop, ambientLow, ground, groundDark; public float sunPower, sunYaw, sunPitch, caustic, rays, bubbles, fogFrom, fogTo; }

    class Puppet { public YouToolPuppet p; public Mesh[] mesh; public int[] from; public Transform t; public Actor a; public Material[] mats; public Vector3[][] v, n; }
    class Part { public Mesh mesh; public Material mat; public Vector3[] v, n; public float[] tua, hair, arm; public Color[] skin; }

    static readonly Dictionary<string, List<Part>> models = new Dictionary<string, List<Part>>();

    public static void Render(YouToolRender.Clip c)
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        models.Clear();
        Look k = c.look;
        QualitySettings.SetQualityLevel(QualitySettings.names.Length - 1, true);
        QualitySettings.shadows = ShadowQuality.All;
        QualitySettings.shadowResolution = ShadowResolution.VeryHigh;
        QualitySettings.shadowCascades = 4;
        QualitySettings.shadowDistance = 45;
        QualitySettings.pixelLightCount = 2;
        RenderSettings.skybox = null;
        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = Hex(k.ambientTop);
        RenderSettings.ambientEquatorColor = Color.Lerp(Hex(k.ambientTop), Hex(k.ambientLow), .5f);
        RenderSettings.ambientGroundColor = Hex(k.ambientLow);
        RenderSettings.fog = true;
        RenderSettings.fogMode = FogMode.Linear;
        RenderSettings.fogColor = Hex(k.sky);
        RenderSettings.fogStartDistance = k.fogFrom;
        RenderSettings.fogEndDistance = k.fogTo;

        var cam = new GameObject("cam").AddComponent<Camera>();
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = Hex(k.sky);
        cam.allowHDR = false;
        cam.allowMSAA = true;
        cam.renderingPath = RenderingPath.Forward;
        cam.nearClipPlane = .1f;
        cam.farClipPlane = 300;
        cam.aspect = (float)c.width / c.height;

        var sun = new GameObject("sun").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.transform.rotation = Quaternion.Euler(k.sunPitch, k.sunYaw, 0);
        sun.color = Hex(k.sun);
        sun.intensity = k.sunPower;
        sun.shadows = LightShadows.Soft;
        sun.shadowStrength = .7f;
        sun.shadowNormalBias = .25f;

        Transform dome = GameObject.CreatePrimitive(PrimitiveType.Sphere).transform;
        dome.localScale = Vector3.one * 400;
        dome.GetComponent<Renderer>().sharedMaterial = Mat("Sky", "_Color", Hex(k.sky), "_Top", Hex(k.top));
        dome.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.Off;
        Ground(k);

        foreach (Prop p in c.props ?? new Prop[0]) Place(p, k);
        var cast = new List<Puppet>();
        foreach (Actor a in c.actors ?? new Actor[0]) cast.Add(Wake(a, k));
        List<Transform> glow = new List<Transform>(); var drift = new List<Vector4>();
        Air(c, k, glow, drift);

        Directory.CreateDirectory(c.folder);
        var desc = new RenderTextureDescriptor(c.width, c.height, RenderTextureFormat.ARGB32, 24) { sRGB = true, msaaSamples = 8 };
        var rt = new RenderTexture(desc);
        var tex = new Texture2D(c.width, c.height, TextureFormat.RGB24, false);
        cam.targetTexture = rt;
        var feet = new Vector4[8];
        for (int f = 0; f < c.frames; f++)
        {
            float sec = f / (float)c.fps;
            Shader.SetGlobalVector("_YTSea", new Vector4(sec * .9f, k.caustic, 0, 0));
            int q = f * 7;
            cam.transform.position = new Vector3(c.camera[q], Mathf.Max(c.camera[q + 1], Height(c.camera[q], c.camera[q + 2]) + .3f), c.camera[q + 2]);
            cam.transform.LookAt(new Vector3(c.camera[q + 3], c.camera[q + 4], c.camera[q + 5]));
            cam.fieldOfView = c.camera[q + 6];
            dome.position = cam.transform.position;
            foreach (Puppet p in cast) Act(p, f);
            for (int i = 0; i < feet.Length; i++)  // bóng mềm dưới chân, mờ dần khi nhân vật rời nền
            {
                feet[i] = Vector4.zero;
                if (i >= cast.Count) continue;
                Vector3 at = cast[i].t.position; float h = cast[i].a.height;
                feet[i] = new Vector4(at.x, at.z, h * .3f, .55f * Mathf.Clamp01(1 - (at.y - Height(at.x, at.z)) / (h * .6f)));
            }
            Shader.SetGlobalVectorArray("_YTFeet", feet);
            for (int i = 0; i < glow.Count; i++) Drift(glow[i], drift[i], sec, cam.transform);
            cam.Render();
            RenderTexture.active = rt;
            tex.ReadPixels(new Rect(0, 0, c.width, c.height), 0, 0);
            File.WriteAllBytes(Path.Combine(c.folder, "f_" + (f + 1).ToString("0000") + ".jpg"), tex.EncodeToJPG(95));
        }
        RenderTexture.active = null;
        cam.targetTexture = null;
        rt.Release();
        UnityEngine.Object.DestroyImmediate(rt);
        UnityEngine.Object.DestroyImmediate(tex);
    }

    static void Act(Puppet p, int frame)
    {
        p.p.Frame(p.a.f, frame);
        int at = frame * (int)YouToolPuppet.C.Count;
        Func<YouToolPuppet.C, float> g = c => p.a.f[at + (int)c];
        float px = g(YouToolPuppet.C.x), pz = g(YouToolPuppet.C.z);
        p.t.position = new Vector3(px, g(YouToolPuppet.C.y) + Height(px, pz), pz);
        p.t.rotation = Quaternion.Euler(0, g(YouToolPuppet.C.yaw), 0) * Quaternion.Euler(g(YouToolPuppet.C.pitch), 0, g(YouToolPuppet.C.roll));
        float tall = 1 + g(YouToolPuppet.C.sq), thin = 1 / Mathf.Sqrt(tall);  // co giãn nhẹ, giữ nguyên thể tích
        p.t.localScale = new Vector3(thin, tall, thin) * p.a.height;
        for (int i = 0; i < p.mesh.Length; i++)
        {
            Array.Copy(p.p.v, p.from[i], p.v[i], 0, p.v[i].Length);
            Array.Copy(p.p.n, p.from[i], p.n[i], 0, p.n[i].Length);
            p.mesh[i].vertices = p.v[i];
            p.mesh[i].normals = p.n[i];
            p.mesh[i].bounds = new Bounds(Vector3.up * .5f, Vector3.one * 4);
            p.mats[i].SetFloat("_Lid", g(YouToolPuppet.C.lid));
            p.mats[i].SetVector("_Talk", new Vector4(g(YouToolPuppet.C.talk), g(YouToolPuppet.C.open), g(YouToolPuppet.C.shape), g(YouToolPuppet.C.smile)));
            p.mats[i].SetVector("_Front", p.t.rotation * p.p.front);
        }
    }

    // ---- nhân vật
    static Puppet Wake(Actor a, Look k)
    {
        List<Part> parts = Load(a.mesh, k, true);
        float tall = 0; int count = 0;
        foreach (Part q in parts) { foreach (Vector3 x in q.v) tall = Mathf.Max(tall, x.y); count += q.v.Length; }
        var v = new List<Vector3>(count); var n = new List<Vector3>(count); var skin = new List<Color>(count);
        var tua = new List<float>(); var hair = new List<float>(); var arm = new List<float>();
        var p = new Puppet { a = a, t = new GameObject("actor").transform, mesh = new Mesh[parts.Count], from = new int[parts.Count], mats = new Material[parts.Count], v = new Vector3[parts.Count][], n = new Vector3[parts.Count][] };
        p.t.localScale = Vector3.one * a.height;
        for (int i = 0; i < parts.Count; i++)
        {
            Part q = parts[i];
            p.from[i] = v.Count;
            p.v[i] = new Vector3[q.v.Length]; p.n[i] = new Vector3[q.v.Length];
            foreach (Vector3 x in q.v) v.Add(x / tall);
            n.AddRange(q.n); skin.AddRange(q.skin);
            Fill(tua, q.tua, q.v.Length); Fill(hair, q.hair, q.v.Length); Fill(arm, q.arm, q.v.Length);
            p.mesh[i] = q.mesh; p.mats[i] = q.mat;
            q.mesh.MarkDynamic();
            q.mesh.SetUVs(1, v.GetRange(p.from[i], q.v.Length));
            Show(q, p.t);
        }
        p.p = new YouToolPuppet(v.ToArray(), n.ToArray(), Any(tua), Any(hair), Any(arm), a.body, a.waist, a.neck, a.neckX, a.head, a.mouth);
        if (a.eyes != null && a.eyes.Length == 8)
        {
            float mid = 0, front = float.MinValue; int m = 0;
            for (int i = 0; i < v.Count; i++) if (Mathf.Abs(v[i].y - a.eyes[1]) < .05f && Mathf.Abs(v[i].x - a.neckX) < a.head) { mid += v[i].z; m++; front = Mathf.Max(front, v[i].z); }
            Color tone = Skin(v, skin, a, m > 0 ? mid / m : 0);
            foreach (Material mat in p.mats)
            {
                mat.SetVector("_EyeA", new Vector4(a.eyes[0], a.eyes[1], a.eyes[2], a.eyes[3]));
                mat.SetVector("_EyeB", new Vector4(a.eyes[4], a.eyes[5], a.eyes[6], a.eyes[7]));
                mat.SetFloat("_EyeZ", m > 0 ? Mathf.Lerp(mid / m, front, .25f) : 0);
                mat.SetColor("_Skin", tone);
                if (a.mouth != null && a.mouth.Length == 3) mat.SetVector("_Mouth", new Vector4(a.mouth[0], a.mouth[1], a.mouth[2], 0));
                mat.SetVector("_Face", new Vector4((a.eyes[0] + a.eyes[4]) / 2, a.eyes[1] - a.head * .2f, a.head * .95f, 0));
            }
        }
        return p;
    }

    // Màu da: lấy từ vùng má ngay dưới hai mắt
    static Color Skin(List<Vector3> v, List<Color> c, Actor a, float mid)
    {
        var found = new List<Color>();
        for (int i = 0; i < v.Count; i++)
            for (int e = 0; e < 8; e += 4)
            {
                float dx = (v[i].x - a.eyes[e]) / a.eyes[e + 2], dy = (v[i].y - a.eyes[e + 1]) / a.eyes[e + 3];
                if (v[i].z > mid && Mathf.Abs(dx) < 1 && dy < -1.25f && dy > -2.2f) found.Add(c[i]);
            }
        if (found.Count == 0) return new Color(1, .82f, .74f);
        found.Sort((x, y) => x.grayscale.CompareTo(y.grayscale));
        return found[found.Count * 3 / 4];  // hơi sáng hơn trung vị, vì má thường có phấn hồng
    }

    static void Fill(List<float> to, float[] a, int n) { for (int i = 0; i < n; i++) to.Add(a.Length == n ? a[i] : 0); }
    static float[] Any(List<float> a) { foreach (float x in a) if (Mathf.Abs(x) > .02f) return a.ToArray(); return new float[0]; }

    // ---- bối cảnh
    static void Place(Prop p, Look k)
    {
        Transform t = new GameObject("prop").transform;
        var b = new Bounds(Vector3.zero, Vector3.zero);
        foreach (Part q in Load(p.mesh, k, false)) { b.Encapsulate(q.mesh.bounds); Show(q, t); }
        t.localScale = Vector3.one * (p.size / Mathf.Max(.01f, Mathf.Max(b.size.x, Mathf.Max(b.size.y, b.size.z))));
        t.position = new Vector3(p.x, Height(p.x, p.z) + p.y - .04f * p.size * .5f, p.z);
        t.rotation = Quaternion.Euler(0, p.yaw, 0);
    }

    static void Show(Part q, Transform t)
    {
        var g = new GameObject("mesh", typeof(MeshFilter), typeof(MeshRenderer));
        g.GetComponent<MeshFilter>().sharedMesh = q.mesh;
        g.GetComponent<Renderer>().sharedMaterial = q.mat;
        g.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.TwoSided;
        g.transform.SetParent(t, false);
    }

    static float Height(float x, float z)  // sân giữa phẳng, xa dần thì nhấp nhô
    {
        float away = Mathf.Clamp01((Mathf.Sqrt(x * x + z * z) - 7) / 14) * Mathf.Clamp01((z + 6) / 8);  // phía máy quay luôn phẳng, không có gò đất che chân
        return away * ((Mathf.PerlinNoise(x * .07f + 40, z * .07f + 40) - .4f) * 3.2f);
    }

    static void Ground(Look k)
    {
        const int N = 180; const float W = 220;
        var v = new Vector3[(N + 1) * (N + 1)]; var tri = new List<int>();
        for (int j = 0; j <= N; j++)
            for (int i = 0; i <= N; i++)
            {
                float x = (i / (float)N - .5f) * W, z = (j / (float)N - .5f) * W;
                v[j * (N + 1) + i] = new Vector3(x, Height(x, z), z);
                if (i < N && j < N) { int p = j * (N + 1) + i; tri.AddRange(new[] { p, p + N + 1, p + 1, p + 1, p + N + 1, p + N + 2 }); }
            }
        var m = new Mesh { indexFormat = IndexFormat.UInt32, vertices = v, triangles = tri.ToArray() };
        m.RecalculateNormals(); m.RecalculateBounds();
        Show(new Part { mesh = m, mat = Mat("Ground", "_Color", Hex(k.ground), "_Dark", Hex(k.groundDark)) }, new GameObject("ground").transform);
    }

    // Tia nắng, bong bóng, bụi sáng
    static void Air(YouToolRender.Clip c, Look k, List<Transform> glow, List<Vector4> drift)
    {
        var rnd = new System.Random(c.seed * 7 + 3);
        Func<float, float, float> r = (a, b) => a + (float)rnd.NextDouble() * (b - a);
        var quad = new Mesh { vertices = new[] { new Vector3(-.5f, -.5f), new Vector3(.5f, -.5f), new Vector3(-.5f, .5f), new Vector3(.5f, .5f) }, uv = new[] { Vector2.zero, Vector2.right, Vector2.up, Vector2.one }, triangles = new[] { 0, 2, 1, 1, 2, 3 } };
        Action<int, int, Color, Func<Vector4>, Func<Vector3>> add = (kind, n, col, place, size) =>
        {
            Material m = Mat("Glow", "_Color", col, null, col);
            m.SetFloat("_Kind", kind);
            for (int i = 0; i < n; i++)
            {
                Transform t = new GameObject("glow", typeof(MeshFilter), typeof(MeshRenderer)).transform;
                t.GetComponent<MeshFilter>().sharedMesh = quad;
                t.GetComponent<Renderer>().sharedMaterial = m;
                t.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.Off;
                t.localScale = size();
                glow.Add(t); drift.Add(place());
            }
        };
        Color beam = Hex(k.sun);
        for (int b = 0; b < 3 && k.rays > 0; b++)
        {
            beam.a = k.rays * (.6f + .3f * b);
            add(0, 4, beam, () => new Vector4(r(-16, 16), 10, r(5, 24), 0), () => new Vector3(r(1.6f, 5), 24, 1));
        }
        add(1, (int)(k.bubbles * 40), new Color(.7f, .95f, 1, .55f), () => new Vector4(r(-9, 9), r(0, 9), r(1.5f, 13), r(.35f, 1))  /* sau lưng nhân vật, không che mặt */, () => Vector3.one * r(.04f, .17f));
        add(2, (int)(k.bubbles * 110) + 20, new Color(1, 1, .95f, .35f), () => new Vector4(r(-10, 10), r(0, 8), r(-5, 12), -r(.03f, .12f)), () => Vector3.one * r(.02f, .06f));
    }

    static void Drift(Transform t, Vector4 d, float sec, Transform cam)
    {
        if (d.w == 0)  // tia nắng nghiêng, mờ tỏ chậm
        {
            t.position = new Vector3(d.x + Mathf.Sin(sec * .25f + d.z) * .5f, d.y, d.z);
            Vector3 to = cam.position - t.position; to.y = 0;
            t.rotation = Quaternion.LookRotation(-to) * Quaternion.Euler(0, 0, 14 + 3 * Mathf.Sin(d.x));
            return;
        }
        float up = d.w > 0 ? d.w : -d.w, y = (d.y + sec * up) % 9;
        t.position = new Vector3(d.x + Mathf.Sin(sec * (.6f + up) + d.z * 3) * .18f, y, d.z + Mathf.Cos(sec * .5f + d.x) * .1f);
        t.rotation = cam.rotation;
    }

    // ---- đọc mô hình
    static List<Part> Load(string path, Look k, bool rig)
    {
        List<Part> parts;
        if (!rig && models.TryGetValue(path, out parts)) return parts;
        parts = new List<Part>();
        using (var r = new BinaryReader(File.OpenRead(path)))
        {
            for (int left = r.ReadInt32(); left > 0; left--)
            {
                float[] p = YouToolRender.Floats(r), n = YouToolRender.Floats(r), uv = YouToolRender.Floats(r);
                var tri = new int[r.ReadInt32()];
                for (int i = 0; i < tri.Length; i++) tri[i] = r.ReadInt32();
                var q = new Part { tua = YouToolRender.Floats(r), hair = YouToolRender.Floats(r), arm = YouToolRender.Floats(r) };
                var color = new Color(r.ReadSingle(), r.ReadSingle(), r.ReadSingle(), r.ReadSingle()).gamma;
                byte[] tex = r.ReadBytes(r.ReadInt32());
                q.v = YouToolRender.Vectors(p);
                q.mesh = new Mesh { indexFormat = IndexFormat.UInt32, vertices = q.v, triangles = tri };
                if (n.Length == p.Length) q.mesh.normals = YouToolRender.Vectors(n); else q.mesh.RecalculateNormals();
                q.n = q.mesh.normals;
                var at = new Vector2[q.v.Length];
                for (int i = 0; i < at.Length && uv.Length == at.Length * 2; i++) at[i] = new Vector2(uv[i * 2], uv[i * 2 + 1]);
                q.mesh.uv = at;
                q.mesh.RecalculateBounds();
                q.mat = Mat("Toon", "_Color", color, "_Shade", Hex(k.shade));
                q.skin = new Color[rig ? at.Length : 0];
                for (int i = 0; i < q.skin.Length; i++) q.skin[i] = color;
                if (tex.Length > 0)
                {
                    var t = new Texture2D(2, 2, TextureFormat.RGBA32, true);
                    if (!t.LoadImage(tex)) throw new Exception("Picture of " + Path.GetFileName(path) + " cannot be read");
                    t.anisoLevel = 8;
                    q.mat.mainTexture = t;
                    for (int i = 0; i < q.skin.Length; i++) q.skin[i] = t.GetPixelBilinear(at[i].x, at[i].y);
                }
                byte[] bump = r.ReadBytes(r.ReadInt32());  // độ gồ ghề và độ bóng, chỉ bản đẹp mới có
                if (bump.Length > 0)
                {
                    var t = new Texture2D(2, 2, TextureFormat.RGBA32, true, true);
                    if (!t.LoadImage(bump)) throw new Exception("Relief of " + Path.GetFileName(path) + " cannot be read");
                    t.anisoLevel = 8;
                    q.mat.SetTexture("_Bump", t);
                    q.mat.SetFloat("_Fine", 1);
                }
                parts.Add(q);
            }
        }
        if (!rig) models[path] = parts;
        return parts;
    }

    static Material Mat(string shader, string a, Color ca, string b, Color cb)
    {
        Shader s = Shader.Find("YouTool/" + shader);
        if (s == null || ShaderUtil.ShaderHasError(s)) throw new Exception("Shader " + shader + " did not compile");
        var m = new Material(s);
        m.SetColor(a, ca);
        if (b != null) m.SetColor(b, cb);
        return m;
    }

    static Color Hex(string h) { Color c; return ColorUtility.TryParseHtmlString(h, out c) ? c : Color.gray; }
}
