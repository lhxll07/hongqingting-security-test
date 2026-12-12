#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""随机圈生成器（授权测试用）。

以之前那条真实轨迹的位置和形状为模板，每圈只做小幅旋转/平移/抖动，
并随机生成速度曲线；默认只生成不提交，加 --upload 才会登录上传。

用法：
    python3 random_lap_test.py --studentno <学号> --distance-km 10
    python3 random_lap_test.py --studentno <学号> --distance-km 10 --upload
"""
import argparse
import getpass
import hashlib
import hmac
import json
import math
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://zhty.xju.edu.cn/appapi/"
SCHOOLNO = "10755"
APPVER = "1.2.22"
TZ = timezone(timedelta(hours=8))
TEMPLATE_LOG = "/tmp/opencode/phone2/run_20261208_191445.log"

ORDER = [
    "v", "uid", "schoolno", "studentno", "begintime", "endtime",
    "distance", "speed", "usetime", "eventno", "ruleid", "path",
    "pointstatus", "platform", "appversion", "location_hash",
    "datalog_enc", "datalog_hash", "timestamp",
]

PAT = re.compile(
    r"reason=accepted_track_point.*?provider=(\w+).*?tsMs=(\d+).*?accuracyM=([\d.]+)"
    r".*?wgsLat=([\d.]+), wgsLng=([\d.]+).*?gcjLat=([\d.]+), gcjLng=([\d.]+)"
    r".*?isMock=(\w+).*?pointNum=(\d+)"
)


def hav(a, b):
    r = 6371000.0
    la1, lo1 = map(math.radians, a)
    la2, lo2 = map(math.radians, b)
    dla, dlo = la2 - la1, lo2 - lo1
    h = math.sin(dla / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(dlo / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
            inside = not inside
    return inside


def polyline_length(pts):
    n = len(pts)
    return sum(math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n))


def load_template_loop(path, target_m=1000.0):
    """从真实轨迹日志提取一条闭合圈，位置保持在原轨迹附近。"""
    pts = {}
    for line in open(path, errors="ignore"):
        m = PAT.search(line)
        if not m:
            continue
        prov, ts, acc, wlat, wlng, glat, glng, mock, num = m.groups()
        pts[int(num)] = (int(ts), float(glat), float(glng))
    raw = [pts[k] for k in sorted(pts)]
    if len(raw) < 10:
        raise RuntimeError(f"模板日志里没有足够的轨迹点: {path}")

    # 按约 2 秒下采样
    sel = [raw[0]]
    for p in raw[1:]:
        if p[0] - sel[-1][0] >= 2000:
            sel.append(p)
    if sel[-1] != raw[-1]:
        sel.append(raw[-1])

    cum = [0.0]
    for i in range(1, len(sel)):
        cum.append(cum[-1] + hav((sel[i - 1][1], sel[i - 1][2]), (sel[i][1], sel[i][2])))
    best = min(
        range(1, len(sel)),
        key=lambda i: abs(cum[i] + hav((sel[i][1], sel[i][2]), (sel[0][1], sel[0][2])) - target_m),
    )
    loop = [(p[1], p[2]) for p in sel[: best + 1]]
    start = loop[0]
    cut = loop[-1]
    gap = hav(cut, start)
    n = max(2, int(gap / 8))
    for k in range(1, n + 1):
        f = k / n
        loop.append((cut[0] + (start[0] - cut[0]) * f, cut[1] + (start[1] - cut[1]) * f))
    return loop


def synthetic_template(area_points, rng, center_lat=43.82503, center_lng=87.57808, radius_m=100.0):
    """日志/JSON 不可用时，在之前真实轨迹的中心生成一个随机闭合圈。"""
    poly = [(lon, lat) for lat, lon in area_points]

    def inside_margin(lat, lon, margin=6.0):
        if not point_in_poly(lon, lat, poly):
            return False
        for ang in range(0, 360, 45):
            dlat = margin * math.cos(math.radians(ang)) / 111320.0
            dlon = margin * math.sin(math.radians(ang)) / (111320.0 * math.cos(math.radians(lat)))
            if not point_in_poly(lon + dlon, lat + dlat, poly):
                return False
        return True

    for radius in (radius_m, 90.0, 80.0, 70.0, 60.0, 50.0, 40.0):
        ph1, ph2 = rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi)
        loop = []
        n = 240
        for i in range(n):
            th = 2 * math.pi * i / n
            r = radius * (1 + 0.08 * math.sin(3 * th + ph1) + 0.05 * math.sin(5 * th + ph2))
            x = r * math.cos(th)
            y = r * math.sin(th)
            lat = center_lat + y / 111320.0
            lon = center_lng + x / (111320.0 * math.cos(math.radians(center_lat)))
            loop.append((lat, lon))
        loop.append(loop[0])
        if all(inside_margin(lat, lon) for lat, lon in loop):
            print(f"[template] synthetic center={center_lat:.5f},{center_lng:.5f} radius={radius:.0f}m")
            return loop
    raise RuntimeError("合成模板放不进区域，请换中心或半径")


def load_template_json(path):
    """从上一次生成的 JSON 里取第一圈作为闭环模板。"""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    pts = [p for p in d.get("points", []) if p.get("lap") == 1]
    if len(pts) < 10:
        raise RuntimeError(f"模板 JSON 里没有足够的第 1 圈点: {path}")
    loop = [(p["lat"], p["lng"]) for p in pts]
    if loop[-1] != loop[0]:
        loop.append(loop[0])
    return loop


def generate_run(template, area_points, rng, target_m):
    lat_ref, lon_ref = template[0]
    m_per_deg_lon = 111320.0 * math.cos(math.radians(lat_ref))
    base_xy = [((lon - lon_ref) * m_per_deg_lon, (lat - lat_ref) * 111320.0) for lat, lon in template]
    perim = polyline_length(base_xy)
    laps = max(1, round(target_m / perim))
    base_speed = rng.uniform(3.35, 3.65)

    points = []
    t = 0.0
    prev_clean = None
    last_record_t = -999.0
    lap_stats = []

    for lap in range(laps):
        theta = math.radians(rng.uniform(-0.22, 0.22))  # 小幅旋转
        dx = rng.uniform(-1.0, 1.0)                      # 小幅平移（米）
        dy = rng.uniform(-1.0, 1.0)
        ph1, ph2, ph3 = rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi)
        amp1 = rng.uniform(0.06, 0.11)
        amp2 = rng.uniform(0.03, 0.05)
        amp3 = rng.uniform(0.01, 0.025)
        lap_factor = rng.uniform(0.93, 1.07)
        lap_start_t = t
        lap_dist = 0.0

        for i, (x, y) in enumerate(base_xy):
            s = i / (len(base_xy) - 1)
            drift_x = 0.40 * math.sin(2 * math.pi * 1.1 * s + ph1)
            drift_y = 0.30 * math.cos(2 * math.pi * 0.9 * s + ph2)
            xr = x * math.cos(theta) - y * math.sin(theta) + dx + drift_x
            yr = x * math.sin(theta) + y * math.cos(theta) + dy + drift_y
            ll_clean = (lat_ref + yr / 111320.0, lon_ref + xr / m_per_deg_lon)

            if prev_clean is not None:
                ds = hav(prev_clean, ll_clean)
                v = base_speed * lap_factor * (
                    1 + amp1 * math.sin(2 * math.pi * 1.6 * s + ph1)
                    + amp2 * math.sin(2 * math.pi * 4.2 * s + ph2)
                    + amp3 * math.sin(2 * math.pi * 8.0 * s + ph3)
                )
                v = min(4.85, max(2.0, v))
                t += ds / v
                lap_dist += ds

            if i == 0 or i == len(base_xy) - 1 or t - last_record_t >= 1.8:
                jx = rng.gauss(0, 0.28)
                jy = rng.gauss(0, 0.28)
                lat = lat_ref + (yr + jy) / 111320.0
                lon = lon_ref + (xr + jx) / m_per_deg_lon
                points.append({
                    "lat": round(lat, 7), "lng": round(lon, 7),
                    "t": round(t, 2), "lap": lap + 1,
                    "acc": round(rng.uniform(1.0, 1.6), 1),
                    "provider": rng.choice(["gps", "fused"]),
                    "sats": rng.randint(10, 14),
                })
                last_record_t = t
            prev_clean = ll_clean

        lap_stats.append({
            "lap": lap + 1,
            "distance_m": round(lap_dist, 1),
            "duration_s": round(t - lap_start_t, 1),
            "avg_speed_mps": round(lap_dist / max(0.001, t - lap_start_t), 3) if t > lap_start_t else 0,
        })

    # 区域校验
    poly = [(lon, lat) for lat, lon in area_points]
    outside = [p for p in points if not point_in_poly(p["lng"], p["lat"], poly)]
    if outside:
        raise RuntimeError(f"有 {len(outside)} 个点超出区域，请换一个种子或减小偏移")

    total_dist = sum(
        hav((points[i - 1]["lat"], points[i - 1]["lng"]), (points[i]["lat"], points[i]["lng"]))
        for i in range(1, len(points))
    )
    total_dur = points[-1]["t"] - points[0]["t"]
    return {
        "laps": laps,
        "loop_perimeter_m": round(perim, 1),
        "distance_m": round(total_dist, 1),
        "duration_s": round(total_dur, 1),
        "avg_speed_mps": round(total_dist / total_dur, 3),
        "speed_kmh": round(total_dist / total_dur * 3.6, 2),
        "pace_min_per_km": round(total_dur / 60 / (total_dist / 1000), 2),
        "lap_stats": lap_stats,
        "points": points,
    }


def parse_begin(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def choose_begin(run, args):
    if args.begin:
        return parse_begin(args.begin)
    now = datetime.now(TZ)
    dur = int(run["duration_s"])
    candidate = now - timedelta(seconds=dur + 90)
    if candidate.date() == now.date():
        return candidate
    midnight = now.replace(hour=0, minute=0, second=30, microsecond=0)
    if (now - midnight).total_seconds() >= dur + 15:
        return midnight
    return (now - timedelta(days=1)).replace(hour=19, minute=0, second=0, microsecond=0)


def login(session, studentno, password):
    r = session.post(BASE + "login.php", data={
        "schoolno": SCHOOLNO, "subtype": "student", "studentno": studentno,
        "pwd": hashlib.md5(password.encode()).hexdigest(),
        "machineno": "hqt-random-lap", "phonebrand": "Xiaomi", "phonemodel": "2206122SC",
        "systype": "android", "sysrelease": "16", "appversion": APPVER,
    }, timeout=20)
    d = r.json()
    if d.get("code") != 0:
        raise RuntimeError(f"登录失败: {d}")
    return d["data"]


def build_payload(run, begin_dt, uid, studentno, ruleid, eventno):
    begin = int(begin_dt.timestamp())
    dur = int(round(run["duration_s"]))
    end = begin + dur
    points = run["points"]
    t0 = points[0]["t"]
    speed_mps = run["distance_m"] / dur

    loc = "@".join(
        f"{p['lat']:.7f},{p['lng']:.7f};{begin + int(round(p['t'] - t0))};"
        f"{p['sats']};null;{p['acc']:.1f};{p['provider']}:{speed_mps:.2f};0.0;1"
        for p in points
    )
    fields = {
        "v": "1", "uid": str(uid), "schoolno": SCHOOLNO, "studentno": studentno,
        "begintime": str(begin), "endtime": str(end),
        "distance": str(int(round(run["distance_m"]))),
        "speed": f"{run['speed_kmh']:.6f}".rstrip("0").rstrip("."),
        "usetime": str(dur), "eventno": str(eventno), "ruleid": str(ruleid),
        "path": "", "pointstatus": "3", "platform": "android", "appversion": APPVER,
        "location_hash": hashlib.sha256(loc.encode()).hexdigest(),
        "datalog_enc": "", "datalog_hash": "", "timestamp": str(int(time.time())),
    }
    canonical = "\n".join(f"{k}={fields[k]}" for k in ORDER)
    return fields, loc, canonical


def main():
    ap = argparse.ArgumentParser(description="随机圈生成器（授权测试，默认 dry-run）")
    ap.add_argument("--studentno", default="", help="学号")
    ap.add_argument("--password", default="", help="密码（不填会提示）")
    ap.add_argument("--distance-km", type=float, default=10.0, help="目标总里程，默认 10km")
    ap.add_argument("--area-id", default="2", help="区域 ID，默认 2")
    ap.add_argument("--begin", default="", help="开始时间 'YYYY-MM-DD HH:MM:SS'")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（默认随机）")
    ap.add_argument("--template-log", default=TEMPLATE_LOG, help="真实轨迹日志路径")
    ap.add_argument("--template-json", default="", help="上一次生成结果的 JSON，取第 1 圈作模板（日志不可用时）")
    ap.add_argument("--synthetic", action="store_true", help="日志/JSON 都没有时，在之前位置合成一个闭合圈")
    ap.add_argument("--upload", action="store_true", help="真正登录并上传")
    ap.add_argument("--json-out", default="", help="保存生成结果的 JSON 路径")
    args = ap.parse_args()

    studentno = args.studentno or input("学号: ").strip()
    seed = args.seed if args.seed is not None else time.time_ns() & 0xFFFFFFFF
    rng = random.Random(seed)
    print(f"[seed] {seed}")

    s = requests.Session()
    s.headers.update({"User-Agent": "okhttp/4.12.0"})
    r = s.post(BASE + "getRunArea.php", data={"schoolno": SCHOOLNO, "studentno": studentno}, timeout=20)
    areas = r.json().get("data") or []
    area = next((a for a in areas if str(a.get("id")) == str(args.area_id)), None) or (areas[0] if areas else None)
    if not area:
        raise SystemExit("没有拿到跑步区域")
    area_points = [tuple(float(x) for x in seg.split(",")) for seg in area["points"].split(";")]
    print(f"[area] {area.get('id')} {area.get('name')} points={len(area_points)}")

    ruleid, eventno = "25", "803"
    r = s.post(BASE + "getRunParam.php", data={"schoolno": SCHOOLNO, "studentno": studentno}, timeout=20)
    plan_data = r.json().get("data") or []
    if plan_data:
        plan = plan_data[0]
        ruleid = str(plan.get("ruleid", ruleid))
        eventno = str(plan.get("eventno", eventno))
        print(f"[plan] ruleid={ruleid} eventno={eventno} speed={plan.get('malespeed')} "
              f"min={plan.get('maleminlimit')} total={plan.get('maletotallimit')} "
              f"max/day={plan.get('mxvldtmsperday')}")

    if args.synthetic:
        template = synthetic_template(area_points, rng)
        template_source = "synthetic@previous-location"
    elif args.template_json:
        template = load_template_json(args.template_json)
        template_source = args.template_json
    else:
        template = load_template_loop(args.template_log, 1000.0)
        template_source = args.template_log
    lat_t, lon_t = template[0]
    m_lon_t = 111320.0 * math.cos(math.radians(lat_t))
    perim_t = polyline_length([((lon - lon_t) * m_lon_t, (lat - lat_t) * 111320.0) for lat, lon in template])
    print(f"[template] {template_source} points={len(template)} "
          f"perimeter={perim_t:.0f}m start={lat_t:.6f},{lon_t:.6f}")

    run = generate_run(template, area_points, rng, args.distance_km * 1000)
    print(f"[gen] laps={run['laps']} loop={run['loop_perimeter_m']:.0f}m "
          f"total={run['distance_m']/1000:.3f}km dur={run['duration_s']/60:.1f}min "
          f"speed={run['speed_kmh']:.1f}km/h pace={run['pace_min_per_km']:.2f}min/km "
          f"points={len(run['points'])}")
    print("[laps] " + ", ".join(
        f"{x['distance_m']:.0f}m/{x['avg_speed_mps']:.2f}mps" for x in run["lap_stats"]
    ))

    if not (1000 <= run["distance_m"] <= 15000):
        raise SystemExit(f"生成里程 {run['distance_m']}m 超出计划范围")

    begin_dt = choose_begin(run, args)
    print(f"[time] begin={begin_dt.isoformat()} "
          f"end={(begin_dt + timedelta(seconds=run['duration_s'])).isoformat()}")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump({"seed": seed, **run}, f, ensure_ascii=False)
        print(f"[json] {args.json_out}")

    if not args.upload:
        print("[dry-run] 未登录、未上传；加 --upload 才会提交")
        return

    password = args.password or getpass.getpass("密码: ")
    data = login(s, studentno, password)
    uid, token = str(data["userid"]), data["upload_token"]
    print(f"[login] uid={uid} name={data.get('studentname')}")

    r = s.post(BASE + "getRunDataSummary.php", data={"schoolno": SCHOOLNO, "studentno": studentno}, timeout=20)
    print("[summary before]", r.text[:300])

    fields, loc, canonical = build_payload(run, begin_dt, uid, studentno, ruleid, eventno)
    payload_sign = hmac.new(token.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    sign = hmac.new(
        token.encode(),
        (token + fields["begintime"] + fields["endtime"] + fields["timestamp"]).encode(),
        hashlib.sha256,
    ).hexdigest()
    body = dict(fields)
    body.update({
        "device_model": "2206122SC", "location": loc, "datalog": "",
        "sign": sign, "upload_token": token,
        "payload_debug_canonical": canonical, "payload_sign": payload_sign,
    })
    print(f"[upload] distance={fields['distance']} usetime={fields['usetime']} "
          f"speed={fields['speed']} points={loc.count('@')+1}")
    r = s.post(BASE + "uploadRunData.php", data=body, timeout=60)
    print("[upload resp]", r.status_code, r.text[:300])

    for i in range(6):
        time.sleep(15)
        r = s.post(BASE + "getRunDataSummary.php", data={"schoolno": SCHOOLNO, "studentno": studentno}, timeout=20)
        print(f"[summary +{(i+1)*15}s]", r.text[:300])
        if i >= 3 and '"cj":"' in r.text:
            break


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)
