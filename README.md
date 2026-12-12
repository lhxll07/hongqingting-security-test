# 红蜻蜓跑步记录测试（私有）

> Private / 内部对抗测试仓库。仅用于开发者在自己的测试账号和测试后端上验证服务端校验强度，请勿公开分发。

## 快速使用

```bash
pip install requests

# 交互输入学号和密码，默认 1km
python3 hqt_batch.py

# 指定学号、里程（公里），密码会提示输入
python3 hqt_batch.py --studentno 你的学号 --distance-km 3

# 连续 7 天，每天 1 条，每条 1.5km
python3 hqt_batch.py --studentno 你的学号 --distance-km 1.5 --days 7

# 只生成不提交
python3 hqt_batch.py --studentno 你的学号 --distance-km 2 --dry-run
```

随机圈生成器（每次生成不同的圈形和速度曲线，默认 dry-run）：

```bash
# 生成约 10km 的随机 10 圈，不上传
python3 random_lap_test.py --studentno 你的学号 --distance-km 10

# 生成并上传
python3 random_lap_test.py --studentno 你的学号 --distance-km 10 --upload
```

随机圈以 `--template-log` 指向的真实轨迹位置为模板，每圈只做小幅旋转/平移/抖动；默认模板是 `/tmp/opencode/phone2/run_20261208_191445.log`，可以用 `--template-log` 指定其他日志。日志不在时，可以用 `--template-json` 指定上一次生成的 JSON，或加 `--synthetic` 在之前的位置合成闭合圈。

常用参数：

```text
--studentno     学号（不填会提示）
--password      密码（不填会提示，建议不填）
--distance-km   每条里程，单位公里，默认 1.0
--pace          配速 min/km，默认 8.3
--days          连续天数，默认 1
--per-day       每天条数，默认 1
--start-date    起始日期 YYYY-MM-DD，默认今天
--ruleid        计划 id，默认 25
--eventno       事件号，默认 803
--area-id       区域 id，默认 2（友好校区）
--dry-run       只生成不提交
```

## 当前测试计划

- 学校：新疆大学 `schoolno=10755`
- 服务端 `getRunParam.php` 对部分账号返回空，App 回退到手机本地缓存计划；现在测试账号能返回计划
- 计划：`ruleid/planId=25`，`eventno=803`，速度 1.5–5 m/s，每日上限 15000m，每天最多 5 次
- 区域：友好校区 `area-id=2`
- 计划要求：1.0km，配速 3.33–11.11 min/km，有效期 2026-09-22 ～ 2027-01-15

如果服务端之后返回了新计划，脚本会优先使用服务端计划；没有则使用上面的默认值。

## 上传协议

`POST https://zhty.xju.edu.cn/appapi/uploadRunData.php`，form-urlencoded。

关键字段：

```text
v=1
uid
schoolno
studentno
begintime / endtime    Unix 秒
distance               米
speed                  km/h
usetime                秒
eventno / ruleid
path                   区域跑为空，路线跑为打卡点 ID
pointstatus=3
platform=android
appversion=1.2.22
location               轨迹点，@ 拼接
location_hash          sha256(location)
timestamp              上传时的 Unix 秒
sign                   HMAC-SHA256(upload_token, upload_token+begintime+endtime+timestamp)
```

轨迹点格式：

```text
纬度,经度;Unix秒;卫星数;null;精度;gps:速度;海拔;有效性
```

多个点用 `@` 连接。脚本按友好校区边界生成轨迹，并在目标里程处截断。

## 测试结果摘要

详见 [SECURITY_REPORT.md](SECURITY_REPORT.md)。

- 正常 1km 区域记录可以计入 `getRunDataSummary.php`。
- 从手机日志提取的真实轨迹（1056m/304s）改时间后上传，汇总从 12.53 → 13.59 公里，确认计入。
- 随机 10 圈记录（9.943km/49.5min，速度曲线随机，点位小幅偏移）上传后，汇总从 13.01 → 22.96 公里（+9.95km），确认计入。
- 同一生成器换随机种子，在第二个测试账号上复测 9.952km/47.7min，汇总同样从 13.01 → 22.96 公里，确认计入。
- 模板日志/JSON 不可用时，在之前位置合成 50m 半径随机圈，31 圈 10.035km，汇总从 22.96 → 32.99 公里，确认计入。
- `payload_sign` 目前服务端不校验，`sign` 是唯一实际校验的签名。
- 重复的 `begintime/endtime` 会返回 `重复记录已丢弃`。
- 距离字段与轨迹不一致、区域不一致、`ruleid/eventno` 不一致的请求在 API 层均返回 `成功`；汇总异步/限额，需进一步观察。
- 结论：需要升级，重点在服务端校验，而不是继续加强客户端风控。

轨迹可视化见 [SECURITY_REPORT.md](SECURITY_REPORT.md) 的 2.1/2.2/2.3 节。

## 文件

```text
hqt_batch.py         基础测试脚本
random_lap_test.py   随机圈生成器 / 上传测试
SECURITY_REPORT.md   对抗测试报告与修复建议
images/              轨迹可视化
README.md            本文件
```
