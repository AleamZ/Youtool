// Moves a character that has no skeleton: every frame bends its mesh from numbers worked out by YouTool (app/acting.py).
// Lengths are in body heights, feet at y = 0, face towards +z.
using System;
using System.Threading.Tasks;
using UnityEngine;

public class YouToolPuppet
{
    // cùng thứ tự với CHANNELS trong acting.py
    public enum C { x, y, z, yaw, pitch, roll, sp, sy, sr, hp, hy, hr, lid, amp, phase, lux, luy, luz, lfx, lfy, lfz, lw, rux, ruy, ruz, rfx, rfy, rfz, rw, talk, open, shape, smile, sq, hx, hz, tx, Count }

    const int Joints = 48;
    public Vector3 front = Vector3.forward;  // hướng mặt sau khi xoay đầu và lưng
    readonly Vector3[] rest, restN;
    public readonly Vector3[] v, n;
    readonly float[] tua, hair, arm;
    readonly string body;
    readonly float waist, neck, neckX, head, tail0, tail1;
    readonly Vector3 axis;  // tâm thân ở eo
    readonly sbyte[] which;  // đỉnh thuộc tay nào: -1 không phải tay, 0 trái, 1 phải
    readonly Vector3 mouth;  // giữa miệng; z là nửa bề rộng, 0 là không biết
    readonly Arm[] arms = new Arm[2];  // 0 trái (-x), 1 phải (+x)

    class Arm { public Vector3 s, e, h; public float len; public bool on, busy; public Quaternion up = Quaternion.identity, fore = Quaternion.identity; public Vector3 e1; }

    public YouToolPuppet(Vector3[] rest, Vector3[] restN, float[] tua, float[] hair, float[] arm, string body, float waist, float neck, float neckX, float head, float[] mouth = null)
    {
        this.rest = rest; this.restN = restN; this.tua = tua; this.hair = hair; this.arm = arm;
        this.body = body; this.waist = waist; this.neck = neck; this.neckX = neckX; this.head = Mathf.Max(.05f, head);
        if (mouth != null && mouth.Length == 3) this.mouth = new Vector3(mouth[0], mouth[1], mouth[2]);
        v = new Vector3[rest.Length]; n = new Vector3[rest.Length];
        Vector3 sum = Vector3.zero; int many = 0;
        tail0 = float.MinValue; tail1 = float.MaxValue;
        foreach (Vector3 p in rest)
        {
            if (Mathf.Abs(p.y - waist) < .04f && Mathf.Abs(p.x - neckX) < .2f) { sum += p; many++; }
            tail0 = Mathf.Max(tail0, p.z); tail1 = Mathf.Min(tail1, p.z);
        }
        axis = many > 0 ? sum / many : new Vector3(0, waist, 0);
        axis.y = waist;
        which = new sbyte[rest.Length];
        float right = 0;
        for (int i = 0; i < arm.Length && arm.Length == rest.Length; i++) right += arm[i] * (rest[i].x - neckX);
        for (int i = 0; i < which.Length; i++) which[i] = (sbyte)(arm.Length != rest.Length || Mathf.Abs(arm[i]) < .02f ? -1 : arm[i] > 0 == right >= 0 ? 1 : 0);
        // dài hơn hẳn hoặc nhiều đỉnh hơn hẳn tay kia là đang cầm đồ; khi đó đo bàn tay theo tay kia
        float l = Reach(0), r = Reach(1); int nl = 0, nr = 0;
        foreach (sbyte s in which) { if (s == 0) nl++; else if (s == 1) nr++; }
        bool both = nl >= 30 && nr >= 30, hl = both && (l > r * 1.25f || nl > nr * 1.5f), hr = both && !hl && (r > l * 1.25f || nr > nl * 1.5f);
        arms[0] = Find(0, Mathf.Min(hl ? Mathf.Min(l, r) : l, .34f), hl); arms[1] = Find(1, Mathf.Min(hr ? Mathf.Min(l, r) : r, .34f), hr);
    }

    Vector3 Root { get { return new Vector3(neckX, neck - .03f, axis.z); } }

    Vector3 Shoulder(int side)
    {
        float near = float.MaxValue;
        for (int i = 0; i < which.Length; i++) if (which[i] == side) near = Mathf.Min(near, (rest[i] - Root).magnitude);
        return Mean(side, p => (p - Root).magnitude < near + .04f);
    }

    float Reach(int side)
    {
        Vector3 s = Shoulder(side); float far = 0;
        for (int i = 0; i < which.Length; i++) if (which[i] == side) far = Mathf.Max(far, (rest[i] - s).magnitude);
        return far;
    }

    // Vai, khuỷu, bàn tay đo ngay trên lưới, từ các đỉnh được đánh dấu là tay
    Arm Find(int side, float far, bool busy)
    {
        var a = new Arm { busy = busy }; int count = 0;
        for (int i = 0; i < which.Length; i++) if (which[i] == side) count++;
        if (count < 30) return a;
        a.s = Shoulder(side);
        a.h = Mean(side, p => { float d = (p - a.s).magnitude / far; return d > .88f && d < 1.02f; });
        a.e = Mean(side, p => { float d = (p - a.s).magnitude / far; return d > .42f && d < .58f; });
        a.len = far;
        a.on = far > .08f && (a.e - a.s).magnitude > .02f && (a.h - a.e).magnitude > .02f;
        return a;
    }

    Vector3 Mean(int side, Func<Vector3, bool> take)
    {
        Vector3 sum = Vector3.zero; int k = 0;
        for (int i = 0; i < rest.Length; i++) if (which[i] == side && take(rest[i])) { sum += rest[i]; k++; }
        return k > 0 ? sum / k : Vector3.zero;
    }

    public bool HasArms { get { return arms[0].on || arms[1].on; } }

    static float Step(float a, float b, float x) { x = Mathf.Clamp01((x - a) / (b - a)); return x * x * (3 - 2 * x); }

    void Pose(int which, float[] f, int at)
    {
        Arm a = arms[which], other = arms[1 - which];
        if (!a.on) return;
        int side = which == 0 ? -1 : 1, k = at + (int)(which == 0 ? C.lux : C.rux), k2 = at + (int)(which == 0 ? C.rux : C.lux);
        // cử chỉ một tay thì dùng tay trống; tay cầm đồ chỉ nhúc nhích để món đồ không quăng ngang mặt
        bool one = other.on && a.busy != other.busy && (f[k + 6] > 0) != (f[k2 + 6] > 0);
        if (one) { if (a.busy) k = -1; else if (f[k + 6] <= 0) k = k2; }
        float w = k < 0 ? 0 : f[k + 6] * (a.busy ? .25f : 1), ph = f[at + (int)C.phase];
        // đi bộ thì tay vung ngược chân, còn lại đung đưa nhẹ
        float sway = body == "human" && f[at + (int)C.pitch] < 12 ? Mathf.Sin(ph) * side * f[at + (int)C.amp] * .8f + 2 * side : Mathf.Sin(ph * .6f + side) * 6;
        float lag = f[at + (int)C.tx] * .22f;
        Quaternion idle = Quaternion.Euler(sway, 0, lag);
        a.up = a.fore = idle;
        if (w > .001f)
        {
            var up = new Vector3(f[k] * side, f[k + 1], f[k + 2]);
            var fore = new Vector3(f[k + 3] * side, f[k + 4], f[k + 5]);
            float most = a.busy ? .5f : 1;
            Quaternion u = Quaternion.RotateTowards(Quaternion.identity, Quaternion.FromToRotation(a.e - a.s, up), 62 * most);
            Quaternion q = Quaternion.RotateTowards(u, Quaternion.FromToRotation(a.h - a.e, fore), 92 * most);
            a.up = Quaternion.Slerp(idle, u, w);
            a.fore = Quaternion.Slerp(idle, q, w);
        }
        a.e1 = a.s + a.up * (a.e - a.s);
    }

    public void Frame(float[] f, int frame)
    {
        int at = frame * (int)C.Count;
        Func<C, float> g = c => f[at + (int)c];
        float amp = g(C.amp), ph = g(C.phase), hx = g(C.hx), hz = g(C.hz), tx = g(C.tx), jaw = g(C.open) * g(C.talk);
        Pose(0, f, at); Pose(1, f, at);
        Quaternion spine = Quaternion.Euler(g(C.sp), g(C.sy), g(C.sr)), headQ = Quaternion.Euler(g(C.hp), g(C.hy), g(C.hr));
        var neckP = new Vector3(neckX, neck, axis.z);
        front = spine * (headQ * Vector3.forward);

        // đuôi cá: chuỗi khúc từ eo xuống, nên đuôi uốn mà không dài ra
        var jp = new Vector3[Joints + 1]; var jq = new Quaternion[Joints + 1];
        jp[0] = axis;
        bool tail = body == "mermaid";
        for (int k = 0; k <= Joints; k++)
        {
            float t = k / (float)Joints, grow = Step(0, .55f, t);
            jq[k] = Quaternion.Euler(Mathf.Sin(ph - 2.2f * t) * amp * grow, 0, Mathf.Sin(ph * .5f - 1.6f * t) * amp * .4f * grow + tx * Mathf.Pow(t, .8f));
            if (k > 0) jp[k] = jp[k - 1] + jq[k] * new Vector3(0, -waist / Joints, 0);
        }
        float swing = amp / 34f;  // 0,5 khi đứng, 1 khi bơi nhanh
        Quaternion legR = Quaternion.Euler(Mathf.Sin(ph) * amp, 0, 0), legL = Quaternion.Euler(-Mathf.Sin(ph) * amp, 0, 0);
        float length = Mathf.Max(.01f, tail0 - tail1);

        Parallel.For(0, rest.Length, i =>
        {
            Vector3 p = rest[i], m = restN[i], r0 = p;
            float below = waist > .01f ? Mathf.Clamp01((waist - r0.y) / waist) : 0;

            if (tua.Length == rest.Length && tua[i] > .001f || body == "jelly" && r0.y < waist)
            {
                float t = tua.Length == rest.Length ? Mathf.Clamp01(tua[i]) : below, k = .05f * (.6f + swing) * Mathf.Pow(t, 1.35f), a = Mathf.Atan2(r0.z - axis.z, r0.x - axis.x);
                p += new Vector3(Mathf.Sin(ph - 2.6f * t + a) * k, Mathf.Abs(Mathf.Sin(ph * .5f)) * k * .5f, Mathf.Cos(ph * .8f - 2.2f * t + a * 2) * k) + new Vector3(tx * .0035f, 0, hz * .6f) * t * t;
            }
            else if (tail && below > 0)
            {
                float j = below * Joints; int k = Mathf.Min((int)j, Joints - 1); float u = j - k;
                var off = new Vector3(p.x - axis.x, 0, p.z - axis.z);
                p = Vector3.Lerp(jp[k] + jq[k] * off, jp[k + 1] + jq[k + 1] * off, u);
                m = jq[k] * m;
            }
            else if (body == "human" && below > 0)
            {
                float w = Step(0, .45f, below), side = Mathf.Clamp(r0.x / .04f, -1, 1) * .5f + .5f;
                Vector3 o = p - axis, legs = Vector3.Lerp(legL * o, legR * o, side);
                p = axis + Vector3.Lerp(o, legs, w);
            }
            else if (body == "fish" || body == "whale")
            {
                float t = Mathf.Clamp01((tail0 - .3f * length - r0.z) / (.7f * length)), k = Mathf.Sin(ph - 1.8f * t) * t * t * .17f * length * (.5f + .5f * swing);
                if (body == "fish") p.x += k; else p.y += k;
            }
            else if (body == "ray")
            {
                float t = Mathf.Clamp01((Mathf.Abs(r0.x) - .08f) / .5f);
                p.y += Mathf.Sin(ph - 1.15f * t) * (.1f + .09f * swing) * Mathf.Pow(t, 1.5f);
            }

            if (mouth.z > 0 && jaw > .01f && r0.z > axis.z && which[i] < 0)  // cằm hạ xuống theo miệng
            {
                float under = mouth.y - r0.y;
                float w = (1 - Step(.2f * head, .75f * head, Mathf.Abs(r0.x - mouth.x))) * Step(-.3f * mouth.z, .8f * mouth.z, under) * (1 - Step(.3f * head, .7f * head, under));
                if (hair.Length == rest.Length) w *= 1 - Mathf.Clamp01(hair[i] * 4);
                p += new Vector3(0, -mouth.z * .55f * jaw * w, 0);
            }

            if (which[i] >= 0)
            {
                Arm a = arms[which[i]];
                if (a.on)
                {
                    float w = Step(.0f, .3f, (r0 - a.s).magnitude / a.len) * Mathf.Clamp01(Mathf.Abs(arm[i]));
                    Vector3 up = a.s + a.up * (p - a.s), lower = a.e1 + a.fore * (p - a.e);
                    float bend = Step(-.14f, .14f, Vector3.Dot(r0 - a.e, (a.h - a.e).normalized) / a.len);
                    p = Vector3.Lerp(p, Vector3.Lerp(up, lower, bend), w);
                    m = Vector3.Lerp(m, Vector3.Lerp(a.up * m, a.fore * m, bend), w);
                }
            }

            if (body != "fish" && body != "whale" && body != "ray" && body != "other")
            {
                if (hair.Length == rest.Length && hair[i] > .001f)
                {
                    float k = hair[i] * hair[i] * (.014f + .012f * swing);
                    p += new Vector3(Mathf.Sin(ph * .45f + r0.y * 5) * k, 0, Mathf.Sin(ph * .4f + r0.y * 4 + 1) * k);
                    float h2 = hair[i] * hair[i], late = Mathf.Sin(ph * .7f - r0.y * 6) * .2f + 1;  // lọn tóc không đung đưa đều như nhau
                    p += new Vector3(hx * late, -(hx * hx + hz * hz) * 1.5f, hz * late) * h2;
                }
                var side = new Vector2(r0.x - neckX, r0.z - axis.z);
                float wh = Step(neck - .05f, neck + .05f, r0.y) * (1 - Step(head * 1.5f, head * 2.6f, side.magnitude));
                if (wh > 0) { p = Vector3.Lerp(p, neckP + headQ * (p - neckP), wh); m = Vector3.Lerp(m, headQ * m, wh); }
                float ws = Step(waist, neck, r0.y);
                if (which[i] >= 0 && arms[which[i]].on) ws = Step(waist, neck, arms[which[i]].s.y);  // cả cánh tay đi theo vai
                p = Vector3.Lerp(p, axis + spine * (p - axis), ws); m = Vector3.Lerp(m, spine * m, ws);
            }
            v[i] = p; n[i] = m.normalized;
        });
    }
}
