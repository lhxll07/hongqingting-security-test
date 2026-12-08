#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞翔的红蜻蜓 / campus_running_app 跑步记录测试脚本（私有内部对抗测试）

用法:
    python3 hqt_batch.py
    python3 hqt_batch.py --studentno 你的学号 --distance-km 3 --days 7
    python3 hqt_batch.py --studentno 学号 --password 密码 --distance-km 1.5

只输入学号/密码即可，里程数用 --distance-km 设定。
默认学校为新疆大学 schoolno=10755；计划默认 ruleid=25, eventno=803。
"""

import argparse
import getpass
import hashlib
import hmac
import json
import math
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://zhty.xju.edu.cn/appapi/"
APPVER = "1.2.22"
MACHINENO = "hqt-test-device"
TZ = timezone(timedelta(hours=8))

SCHOOLNO = "10755"
STUDENTNO = ""
PASSWORD = ""
RULEID = "25"
EVENTNO = "803"
AREA_ID = "2"

ORDER = [
    "v", "uid", "schoolno", "studentno", "begintime", "endtime",
    "distance", "speed", "usetime", "eventno", "ruleid", "path",
    "pointstatus", "platform", "appversion", "location_hash",
    "datalog_enc", "datalog_hash", "timestamp",
]


def md5_hex(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def haversine(a, b):
    r = 6371000.0
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


class Client:
    def __init__(self):
        self.base = BASE.rstrip("/") + "/"
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": "okhttp/4.12.0"})
        self.uid = None
        self.upload_token = None

    def login(self):
        r = self.s.post(
            self.base + "login.php",
            data={
                "schoolno": SCHOOLNO,
                "subtype": "student",
                "studentno": STUDENTNO,
                "pwd": md5_hex(PASSWORD),
                "machineno": MACHINENO,
                "phonebrand": "Google",
                "phonemodel": "Pixel_6",
                "systype": "android",
                "sysrelease": "14",
                "appversion": APPVER,
            },
            timeout=20,
        )
        d = r.json()
        if d.get("code") != 0:
            raise RuntimeError(f"登录失败: {d}")
        data = d["data"]
        self.uid = str(data["userid"])
        self.upload_token = data["upload_token"]
        print(f"[login] uid={self.uid} name={data.get('studentname')}")
        return data

    def fetch_plan(self):
        r = self.s.post(
            self.base + "getRunParam.php",
            data={"schoolno": SCHOOLNO, "studentno": STUDENTNO},
            timeout=20,
        )
        data = r.json().get("data") or []
        if data:
            print("[plan] 服务端计划:", json.dumps(data[0], ensure_ascii=False)[:500])
            return data[0]
        print(f"[plan] 服务端无计划，使用缓存计划 ruleid={RULEID} eventno={EVENTNO}")
        return None

    def fetch_areas(self):
        r = self.s.post(
            self.base + "getRunArea.php",
            data={"schoolno": SCHOOLNO, "studentno": STUDENTNO},
            timeout=20,
        )
        return r.json().get("data") or []

    def fetch_summary(self):
        r = self.s.post(
            self.base + "getRunDataSummary.php",
            data={"schoolno": SCHOOLNO, "studentno": STUDENTNO},
            timeout=20,
        )
        return r.json()

    def upload(self, payload):
        canonical = "\n".join(f"{k}={payload.get(k, '')}" for k in ORDER)
        payload_sign = hmac.new(
            self.upload_token.encode(), canonical.encode(), hashlib.sha256
        ).hexdigest()
        sign = hmac.new(
            self.upload_token.encode(),
            (self.upload_token + payload["begintime"] + payload["endtime"] + payload["timestamp"]).encode(),
            hashlib.sha256,
        ).hexdigest()
        body = dict(payload)
        body.update({
            "datalog": "",
            "sign": sign,
            "upload_token": self.upload_token,
            "payload_debug_canonical": canonical,
            "payload_sign": payload_sign,
        })
        r = self.s.post(self.base + "uploadRunData.php", data=body, timeout=30)
        try:
            return r.json()
        except Exception:
            return {"code": -1, "msg": r.text[:300]}


def dense_area(area):
    coords = []
    for seg in area["points"].split(";"):
        lat, lng = [float(x) for x in seg.split(",")]
        coords.append((lat, lng))
    coords.append(coords[0])
    out = []
    for i in range(len(coords) - 1):
        a, b = coords[i], coords[i + 1]
        dist = haversine(a, b)
        n = max(1, int(dist / 5))
        for k in range(n):
            f = k / n
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
    out.append(coords[-1])
    return out


def make_track(area, distance_m, pace, start_dt, rng):
    speed_mps = 1000.0 / (pace * 60.0)
    dense = dense_area(area)
    offset = rng.randrange(0, len(dense) - 1)
    dense = dense[offset:] + dense[:offset]

    track = []
    acc = 0.0
    next_sample = 0.0
    prev = dense[0]
    track.append((prev[0], prev[1], 0.0))
    for p in dense[1:]:
        acc += haversine(prev, p)
        if acc >= next_sample:
            track.append((p[0], p[1], acc / speed_mps))
            next_sample = acc + 20.0
        prev = p
        if acc >= distance_m:
            break

    begintime = int(start_dt.timestamp())
    duration = max(30, int(round(track[-1][2])))
    endtime = begintime + duration
    location = "@".join(
        f"{lat:.6f},{lng:.6f};{begintime + int(ts)};12;null;5.0;gps:{speed_mps:.1f};0.0;1"
        for lat, lng, ts in track
    )
    return {
        "location": location,
        "distance_m": int(round(acc)),
        "duration": duration,
        "begintime": begintime,
        "endtime": endtime,
        "speed_kmh": 60.0 / pace,
    }


def choose_start(date_, index, duration, now):
    base = date_.replace(hour=7 + (index * 4) % 12, minute=(index * 17) % 60, second=0, microsecond=0)
    if base.tzinfo is None:
        base = base.replace(tzinfo=TZ)
    if base + timedelta(seconds=duration) > now:
        base = now - timedelta(seconds=duration + 300 + index * 360)
    return base


def main():
    global SCHOOLNO, STUDENTNO, PASSWORD, RULEID, EVENTNO, AREA_ID

    ap = argparse.ArgumentParser(description="红蜻蜓跑步记录测试（私有内部使用）")
    ap.add_argument("--studentno", default="", help="学号")
    ap.add_argument("--password", default="", help="密码（不填会提示输入）")
    ap.add_argument("--schoolno", default="10755", help="学校编号，默认新疆大学 10755")
    ap.add_argument("--distance-km", type=float, default=1.0, help="每条记录里程（公里），默认 1.0")
    ap.add_argument("--pace", type=float, default=8.3, help="配速 min/km，默认 8.3")
    ap.add_argument("--days", type=int, default=1, help="连续天数，默认 1")
    ap.add_argument("--per-day", type=int, default=1, help="每天条数，默认 1")
    ap.add_argument("--start-date", default=None, help="起始日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--ruleid", default="25", help="计划 id，默认 25")
    ap.add_argument("--eventno", default="803", help="事件号，默认 803")
    ap.add_argument("--area-id", default="2", help="区域 id，默认 2")
    ap.add_argument("--seed", type=int, default=None, help="随机种子")
    ap.add_argument("--dry-run", action="store_true", help="只生成不提交")
    args = ap.parse_args()

    SCHOOLNO = args.schoolno
    STUDENTNO = args.studentno or input("学号: ").strip()
    PASSWORD = args.password or getpass.getpass("密码: ")
    RULEID = args.ruleid
    EVENTNO = args.eventno
    AREA_ID = args.area_id
    if not STUDENTNO or not PASSWORD:
        raise SystemExit("需要学号和密码")

    rng = random.Random(args.seed)
    now = datetime.now(TZ)
    start_date = (
        datetime.strptime(args.start_date, "%Y-%m-%d").replace(tzinfo=TZ)
        if args.start_date else now.replace(hour=0, minute=0, second=0, microsecond=0)
    )
    distance_m = args.distance_km * 1000.0

    client = Client()
    client.login()
    server_plan = client.fetch_plan()
    if server_plan:
        for key in ("id", "planid", "ruleid"):
            if key in server_plan:
                RULEID = str(server_plan[key])
                break
        for key in ("eventno", "eventNo"):
            if key in server_plan:
                EVENTNO = str(server_plan[key])
                break

    areas = client.fetch_areas()
    area = next((a for a in areas if str(a.get("id")) == str(AREA_ID)), None) or (areas[0] if areas else None)
    if not area:
        raise RuntimeError("没有拿到跑步区域")
    print(f"[area] {area.get('id')} {area.get('name')} eventno={area.get('eventno')}")
    print("[summary before]", json.dumps(client.fetch_summary(), ensure_ascii=False))

    total = 0
    for day in range(args.days):
        date_ = start_date + timedelta(days=day)
        for idx in range(args.per_day):
            speed_mps = 1000.0 / (args.pace * 60.0)
            est = max(30, int(distance_m / speed_mps))
            start_dt = choose_start(date_, idx, est, now)
            track = make_track(area, distance_m, args.pace, start_dt, rng)
            payload = {
                "v": "1",
                "uid": client.uid,
                "schoolno": SCHOOLNO,
                "studentno": STUDENTNO,
                "begintime": str(track["begintime"]),
                "endtime": str(track["endtime"]),
                "distance": str(track["distance_m"]),
                "speed": f"{track['speed_kmh']:.6f}".rstrip("0").rstrip("."),
                "usetime": str(track["duration"]),
                "eventno": EVENTNO,
                "ruleid": RULEID,
                "path": "",
                "pointstatus": "3",
                "platform": "android",
                "appversion": APPVER,
                "location_hash": hashlib.sha256(track["location"].encode()).hexdigest(),
                "datalog_enc": "",
                "datalog_hash": "",
                "timestamp": str(int(time.time())),
                "device_model": "Pixel 6",
                "location": track["location"],
            }
            print(
                f"[gen] {start_dt.isoformat()} {track['distance_m']}m "
                f"{track['duration']}s pace={args.pace}"
            )
            if args.dry_run:
                print(json.dumps({k: (v[:60] + "..." if k == "location" else v) for k, v in payload.items()},
                                 ensure_ascii=False))
                total += 1
                continue
            print("[upload]", json.dumps(client.upload(payload), ensure_ascii=False))
            total += 1
            time.sleep(0.8)

    print("[summary after]", json.dumps(client.fetch_summary(), ensure_ascii=False))
    print(f"[done] submitted={total}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)
