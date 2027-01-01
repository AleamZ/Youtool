// Runs inside Unity: Unity -batchmode -projectPath <dir> -executeMethod YouToolRender.Run -ytspec <file>
// Builds looping 3D shots from plain data. The AI never supplies code, only shapes, colours and motions.
using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class YouToolRender
{
    [Serializable] public class Obj { public string shape, color, motion; public float x, y, z, size; }
    [Serializable] public class Clip { public string kind, folder, dark, mid, accent, mesh; public int width, height, fps, frames, seed; public Obj[] objects; public YouToolStage.Look look; public YouToolStage.Actor[] actors; public YouToolStage.Prop[] props; public float[] camera; }
    [Serializable] public class Job { public Clip[] clips; }

    class Mover { public Transform t; public string motion; public Vector3 pos, tilt; public float size, phase; }

    const int ColorSpaceChanged = 10;  // YouTool chạy lại một lần khi gặp mã này
    static readonly Dictionary<string, Material> materials = new Dictionary<string, Material>();

    public static void Run()
    {
        try
        {
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) throw new Exception("Unity has no graphics device");
            if (PlayerSettings.colorSpace != ColorSpace.Linear)
            {
                PlayerSettings.colorSpace = ColorSpace.Linear;
                AssetDatabase.SaveAssets();
                EditorApplication.Exit(ColorSpaceChanged);
                return;
            }
            string[] a = Environment.GetCommandLineArgs();
            Job job = JsonUtility.FromJson<Job>(File.ReadAllText(a[Array.IndexOf(a, "-ytspec") + 1]));
            ShaderUtil.allowAsyncCompilation = false;
            foreach (Clip c in job.clips) if (c.kind == "act") YouToolStage.Render(c); else Render(c);
            Debug.Log("YOUTOOL OK");
            EditorApplication.Exit(0);
        }
        catch (Exception e)
        {
            Debug.LogError("YOUTOOL FAIL " + e);
            EditorApplication.Exit(4);
        }
    }

    static void Render(Clip c)
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        materials.Clear();
        QualitySettings.SetQualityLevel(QualitySettings.names.Length - 1, true);
        QualitySettings.shadows = ShadowQuality.All;
        QualitySettings.shadowResolution = ShadowResolution.VeryHigh;
        QualitySettings.shadowCascades = 4;
        QualitySettings.pixelLightCount = 6;
        bool back = c.kind == "backdrop";
        Color bg = Hex(back ? c.dark : c.mid);
        RenderSettings.skybox = null;
        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = Color.Lerp(bg, Color.white, back ? .15f : .45f);
        RenderSettings.ambientEquatorColor = Color.Lerp(bg, Color.white, back ? .05f : .25f);
        RenderSettings.ambientGroundColor = bg * .6f;
        RenderSettings.fog = true;
        RenderSettings.fogMode = FogMode.Linear;
        RenderSettings.fogColor = bg;

        var cam = new GameObject("cam").AddComponent<Camera>();
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = bg;
        cam.allowHDR = false;
        cam.allowMSAA = true;
        cam.renderingPath = RenderingPath.Forward;
        cam.nearClipPlane = .1f;
        cam.farClipPlane = 400;
        // ống kính 50 mm: cạnh dài của khung hình luôn nhìn được 39,6 độ
        cam.aspect = (float)c.width / c.height;
        cam.fieldOfView = c.height >= c.width ? 39.6f : 2 * Mathf.Atan(Mathf.Tan(19.8f * Mathf.Deg2Rad) * c.height / c.width) * Mathf.Rad2Deg;
        Sun(new Vector3(48, -35, 0), back ? .7f : 1.15f, true);
        Sun(new Vector3(25, 130, 0), back ? .25f : .35f, false);

        var movers = new List<Mover>();
        var fit = new List<Vector4>();  // các khối cầu phải nằm trọn trong khung: tâm và bán kính
        float top = 1, dist;
        if (back)
        {
            dist = 14;
            Backdrop(c, movers, cam.fieldOfView * Mathf.Deg2Rad);
            RenderSettings.fogStartDistance = 9;
            RenderSettings.fogEndDistance = 30;
        }
        else
        {
            GameObject floor = Primitive(PrimitiveType.Plane, null, Vector3.zero, Vector3.one * 40);
            floor.GetComponent<Renderer>().sharedMaterial = Paint(bg, .25f);
            if (!string.IsNullOrEmpty(c.mesh))  // một mô hình 3D đứng xoay trên bục
            {
                const float tall = 3.2f, foot = .25f;
                Transform stand = Shape("cylinder", Paint(Color.Lerp(bg, Color.white, .35f), .5f));
                stand.localScale = new Vector3(2.1f, foot / 2, 2.1f);
                stand.position = new Vector3(0, foot / 2, 0);
                movers.Add(new Mover { t = Model(c.mesh), motion = "spin", pos = new Vector3(0, foot, 0), size = tall, tilt = new Vector3(0, 180, 0) });  // mặt trước của glTF nhìn về +z, máy quay ở phía -z
                top = tall + foot;
                fit.Add(new Vector4(0, foot + tall / 2, 0, tall / 2));
                foreach (float x in new[] { -2.1f, 2.1f }) { fit.Add(new Vector4(x, 0, 0, .1f)); fit.Add(new Vector4(0, 0, x, .1f)); }
            }
            foreach (Obj o in c.objects ?? new Obj[0])
            {
                float s = Mathf.Max(.1f, Mathf.Abs(o.size));
                var p = new Vector3(o.x, Mathf.Max(o.z, s), o.y);  // z hướng lên trong kịch bản, y hướng lên trong Unity
                top = Mathf.Max(top, p.y + s);
                movers.Add(new Mover { t = Shape(o.shape, Paint(Named(o.color), .55f)), motion = o.motion, pos = p, size = s });
            }
            foreach (Mover m in movers) if (m.motion == "orbit" && Hits(m, movers)) m.motion = "bounce";  // không bay xuyên qua vật khác
            dist = Fit(cam, movers, fit, top);
            RenderSettings.fogStartDistance = dist * 1.4f;
            RenderSettings.fogEndDistance = dist * 4;
        }
        QualitySettings.shadowDistance = dist * 2.5f;

        Directory.CreateDirectory(c.folder);
        var desc = new RenderTextureDescriptor(c.width, c.height, RenderTextureFormat.ARGB32, 24) { sRGB = true, msaaSamples = 8 };
        var rt = new RenderTexture(desc);
        var tex = new Texture2D(c.width, c.height, TextureFormat.RGB24, false);
        cam.targetTexture = rt;
        for (int f = 0; f < c.frames; f++)
        {
            float a = 2 * Mathf.PI * f / c.frames;  // khung cuối nối liền khung đầu
            foreach (Mover m in movers) Move(m, a);
            if (back)
            {
                cam.transform.position = new Vector3(Mathf.Sin(a) * .5f, Mathf.Cos(a) * .25f, -dist);
                cam.transform.rotation = Quaternion.identity;
            }
            else
            {
                Look(cam, a, dist, top);
            }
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

    static void Look(Camera cam, float a, float dist, float top)
    {
        float turn = Mathf.Atan2(.25f, 1) + Mathf.Sin(a) * .09f, r = dist * 1.03f;
        cam.transform.position = new Vector3(Mathf.Sin(turn) * r, top * .5f + dist * .28f, -Mathf.Cos(turn) * r);
        cam.transform.LookAt(new Vector3(0, top / 2, 0));
    }

    // Khoảng cách gần nhất mà mọi vật vẫn nằm trọn trong khung suốt vòng lặp, chừa lề 8%
    static float Fit(Camera cam, List<Mover> movers, List<Vector4> still, float top)
    {
        float ty = Mathf.Tan(cam.fieldOfView * Mathf.Deg2Rad / 2) * .92f, tx = ty * cam.aspect, dist = 5;
        for (int step = 0; step < 80; step++, dist *= 1.05f)
        {
            bool ok = true;
            for (int i = 0; i < 24 && ok; i++)
            {
                float a = 2 * Mathf.PI * i / 24;
                Look(cam, a, dist, top);
                foreach (Vector4 b in still) ok &= Inside(cam.transform, b, b.w, tx, ty);
                if (still.Count == 0) foreach (Mover m in movers) { Move(m, a); ok &= Inside(cam.transform, m.t.position, m.size * 1.2f, tx, ty); }
            }
            if (ok) break;
        }
        return dist;
    }

    static bool Inside(Transform cam, Vector3 p, float r, float tx, float ty)
    {
        Vector3 q = cam.InverseTransformPoint(p);
        return q.z > r && Mathf.Abs(q.x) + r < q.z * tx && Mathf.Abs(q.y) + r < q.z * ty;
    }

    static bool Hits(Mover m, List<Mover> all)
    {
        float r = new Vector2(m.pos.x, m.pos.z).magnitude;
        foreach (Mover o in all)
            if (o != m && Mathf.Abs(new Vector2(o.pos.x, o.pos.z).magnitude - r) < (m.size + o.size) * 1.1f && Mathf.Abs(o.pos.y - m.pos.y) < (m.size + o.size) * 1.1f) return true;
        return false;
    }

    static void Move(Mover m, float a)
    {
        Vector3 p = m.pos;
        float k = m.size, spin = 0;
        switch (m.motion)
        {
            case "spin": spin = a; break;
            case "bounce": p.y += Mathf.Abs(Mathf.Sin(a)) * k; break;
            case "orbit":
                float r = new Vector2(p.x, p.z).magnitude, at = Mathf.Atan2(p.z, p.x) + a;
                p.x = r * Mathf.Cos(at); p.z = r * Mathf.Sin(at); break;
            case "grow": k *= 1 + .12f * Mathf.Sin(a); break;
            case "float": p.y += Mathf.Sin(a + m.phase) * .6f; spin = a; break;
        }
        m.t.position = p;
        m.t.localScale = Vector3.one * k;
        m.t.rotation = Quaternion.Euler(m.tilt) * Quaternion.Euler(0, -spin * Mathf.Rad2Deg, 0);
    }

    // Nền động cho cảnh chữ: các khối tối màu trôi chậm quanh mép, chừa phần giữa cho chữ
    static void Backdrop(Clip c, List<Mover> movers, float fov)
    {
        var rnd = new System.Random(c.seed);
        string[] shapes = { "sphere", "torus", "sphere", "cone", "torus" };
        for (int i = 0; i < 16; i++)
        {
            float depth = i * 5 % 16 * .8f, h = (14 + depth) * Mathf.Tan(fov / 2), w = h * c.width / c.height;
            float ang = (i + (float)rnd.NextDouble() * .6f) / 16 * 2 * Mathf.PI, far = .8f + (float)rnd.NextDouble() * .3f;
            Color col = i % 5 == 0 ? Color.Lerp(Hex(c.mid), Hex(c.accent), .45f) : Color.Lerp(Hex(c.dark), Hex(c.mid), .45f + (float)rnd.NextDouble() * .55f);
            movers.Add(new Mover
            {
                t = Shape(shapes[rnd.Next(shapes.Length)], Paint(col, .35f)), motion = "float", phase = (float)rnd.NextDouble() * 6.28f,
                pos = new Vector3(Mathf.Cos(ang) * w * far, Mathf.Sin(ang) * h * far, depth), size = .35f + (float)rnd.NextDouble() * .75f,
                tilt = new Vector3(rnd.Next(-50, 50), rnd.Next(360), rnd.Next(-50, 50))
            });
        }
    }

    static void Sun(Vector3 angles, float power, bool shadow)
    {
        var l = new GameObject("light").AddComponent<Light>();
        l.type = LightType.Directional;
        l.transform.rotation = Quaternion.Euler(angles);
        l.intensity = power;
        l.shadows = shadow ? LightShadows.Soft : LightShadows.None;
        l.shadowStrength = .75f;
        l.shadowNormalBias = .2f;
    }

    // ---- hình khối, bán kính 1 quanh gốc tọa độ
    static Transform Shape(string shape, Material m)
    {
        var root = new GameObject(shape).transform;
        switch (shape)
        {
            case "cube": Primitive(PrimitiveType.Cube, root, Vector3.zero, Vector3.one * 1.6f); break;
            case "cylinder": Lathe(root, new[] { new Vector2(0, -1), new Vector2(1, -1), new Vector2(1, 1), new Vector2(0, 1) }); break;
            case "cone": Lathe(root, new[] { new Vector2(0, -1), new Vector2(1, -1), new Vector2(0, 1) }); break;
            case "torus": Torus(root, 1, .25f); break;
            case "monkey":
                Ball(root, Vector3.zero, new Vector3(.75f, .75f, .7f));
                Ball(root, new Vector3(-.8f, .15f, 0), new Vector3(.3f, .3f, .12f));
                Ball(root, new Vector3(.8f, .15f, 0), new Vector3(.3f, .3f, .12f));
                Ball(root, new Vector3(0, -.25f, -.55f), new Vector3(.45f, .32f, .25f));
                break;
            default: Ball(root, Vector3.zero, Vector3.one); break;
        }
        foreach (Renderer r in root.GetComponentsInChildren<Renderer>()) r.sharedMaterial = m;
        return root;
    }

    // Đọc file số liệu do YouTool tách ra từ GLB
    static Transform Model(string path)
    {
        var root = new GameObject("model").transform;
        using (var r = new BinaryReader(File.OpenRead(path)))
        {
            for (int left = r.ReadInt32(); left > 0; left--)
            {
                float[] p = Floats(r), n = Floats(r), uv = Floats(r);
                var tri = new int[r.ReadInt32()];
                for (int i = 0; i < tri.Length; i++) tri[i] = r.ReadInt32();
                var color = new Color(r.ReadSingle(), r.ReadSingle(), r.ReadSingle(), r.ReadSingle());
                byte[] tex = r.ReadBytes(r.ReadInt32());
                var mesh = new Mesh { indexFormat = IndexFormat.UInt32 };
                mesh.vertices = Vectors(p);
                mesh.triangles = tri;
                if (n.Length == p.Length) mesh.normals = Vectors(n); else mesh.RecalculateNormals();
                if (uv.Length / 2 == p.Length / 3)
                {
                    var v = new Vector2[uv.Length / 2];
                    for (int i = 0; i < v.Length; i++) v[i] = new Vector2(uv[i * 2], uv[i * 2 + 1]);
                    mesh.uv = v;
                }
                mesh.RecalculateBounds();
                color.a = 1;
                var m = new Material(Paint(color.gamma, .3f));  // màu trong glTF là tuyến tính
                if (tex.Length > 0)
                {
                    var t = new Texture2D(2, 2, TextureFormat.RGBA32, true);
                    t.LoadImage(tex);
                    t.anisoLevel = 8;
                    m.mainTexture = t;
                }
                var g = new GameObject("mesh", typeof(MeshFilter), typeof(MeshRenderer));
                g.GetComponent<MeshFilter>().sharedMesh = mesh;
                g.GetComponent<Renderer>().sharedMaterial = m;
                g.GetComponent<Renderer>().shadowCastingMode = ShadowCastingMode.TwoSided;  // mô hình AI thường hở, bóng dễ bị vệt sáng
                g.transform.SetParent(root, false);
            }
        }
        return root;
    }

    public static float[] Floats(BinaryReader r)
    {
        var a = new float[r.ReadInt32()];
        Buffer.BlockCopy(r.ReadBytes(a.Length * 4), 0, a, 0, a.Length * 4);
        return a;
    }

    public static Vector3[] Vectors(float[] a)
    {
        var v = new Vector3[a.Length / 3];
        for (int i = 0; i < v.Length; i++) v[i] = new Vector3(a[i * 3], a[i * 3 + 1], a[i * 3 + 2]);
        return v;
    }

    static GameObject Primitive(PrimitiveType type, Transform parent, Vector3 pos, Vector3 scale)
    {
        GameObject g = GameObject.CreatePrimitive(type);
        g.transform.SetParent(parent, false);
        g.transform.localPosition = pos;
        g.transform.localScale = scale;
        return g;
    }

    static void Lathe(Transform root, Vector2[] profile)
    {
        const int N = 72;
        var v = new List<Vector3>(); var n = new List<Vector3>(); var tri = new List<int>();
        for (int s = 0; s + 1 < profile.Length; s++)  // mỗi đoạn có đỉnh riêng để cạnh sắc nét
        {
            Vector2 a = profile[s], b = profile[s + 1], nn = new Vector2(b.y - a.y, a.x - b.x).normalized;
            int b0 = v.Count;
            for (int i = 0; i <= N; i++)
            {
                float t = 2 * Mathf.PI * i / N, x = Mathf.Cos(t), z = Mathf.Sin(t);
                v.Add(new Vector3(a.x * x, a.y, a.x * z)); v.Add(new Vector3(b.x * x, b.y, b.x * z));
                n.Add(new Vector3(nn.x * x, nn.y, nn.x * z)); n.Add(new Vector3(nn.x * x, nn.y, nn.x * z));
            }
            Strip(tri, b0, N);
        }
        Build(root, v, n, tri);
    }

    static void Torus(Transform root, float major, float minor)
    {
        const int N = 72, K = 28;
        var v = new List<Vector3>(); var n = new List<Vector3>(); var tri = new List<int>();
        for (int k = 0; k < K; k++)
        {
            int b0 = v.Count;
            for (int i = 0; i <= N; i++)
            {
                float t = 2 * Mathf.PI * i / N;
                for (int e = 0; e < 2; e++)
                {
                    float u = 2 * Mathf.PI * (k + e) / K;
                    var nn = new Vector3(Mathf.Cos(u) * Mathf.Cos(t), Mathf.Sin(u), Mathf.Cos(u) * Mathf.Sin(t));
                    v.Add(new Vector3(Mathf.Cos(t), 0, Mathf.Sin(t)) * major + nn * minor); n.Add(nn);
                }
            }
            Strip(tri, b0, N);
        }
        Build(root, v, n, tri);
    }

    static void Ball(Transform root, Vector3 pos, Vector3 scale)  // mịn hơn quả cầu có sẵn của Unity
    {
        const int N = 72, K = 36;
        var v = new List<Vector3>(); var tri = new List<int>();
        for (int k = 0; k < K; k++)
        {
            int b0 = v.Count;
            for (int i = 0; i <= N; i++)
                for (int e = 0; e < 2; e++)
                {
                    float t = 2 * Mathf.PI * i / N, u = Mathf.PI * ((k + e) / (float)K - .5f);
                    v.Add(new Vector3(Mathf.Cos(u) * Mathf.Cos(t), Mathf.Sin(u), Mathf.Cos(u) * Mathf.Sin(t)));
                }
            Strip(tri, b0, N);
        }
        Transform g = Build(root, v, v, tri);
        g.localPosition = pos;
        g.localScale = scale;
    }

    static void Strip(List<int> tri, int b0, int n)
    {
        for (int i = 0; i < n; i++)
        {
            int p = b0 + i * 2;
            tri.AddRange(new[] { p, p + 1, p + 2, p + 2, p + 1, p + 3 });
        }
    }

    static Transform Build(Transform root, List<Vector3> v, List<Vector3> n, List<int> tri)
    {
        var mesh = new Mesh();
        mesh.SetVertices(v); mesh.SetNormals(n); mesh.SetTriangles(tri, 0);
        mesh.RecalculateBounds();
        var g = new GameObject("mesh", typeof(MeshFilter), typeof(MeshRenderer));
        g.GetComponent<MeshFilter>().sharedMesh = mesh;
        g.transform.SetParent(root, false);
        return g.transform;
    }

    static Material Paint(Color c, float gloss)
    {
        string key = c + "/" + gloss;
        Material m;
        if (materials.TryGetValue(key, out m)) return m;
        Shader s = Shader.Find("Standard");
        if (s == null) throw new Exception("Standard shader not found");
        m = new Material(s) { color = c };
        m.SetFloat("_Glossiness", gloss);
        m.SetFloat("_GlossyReflections", 0);
        m.EnableKeyword("_GLOSSYREFLECTIONS_OFF");
        return materials[key] = m;
    }

    static Color Hex(string h) { Color c; return ColorUtility.TryParseHtmlString(h, out c) ? c : Color.gray; }

    static Color Named(string n)
    {
        switch (n)
        {
            case "blue": return Hex("#3f8af2");
            case "orange": return Hex("#ff9430");
            case "green": return Hex("#3fc97b");
            case "red": return Hex("#ec3b41");
            case "yellow": return Hex("#ffd233");
            case "purple": return Hex("#9f50e6");
            case "white": return Hex("#f3f3f3");
            default: return Hex("#8a8f96");
        }
    }
}
