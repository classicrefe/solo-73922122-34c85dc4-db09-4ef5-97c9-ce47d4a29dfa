# 纸本展品解说场亮灯计划

展务用来确定哪些解说场能全程亮灯的服务：登记各件纸本展品当天的光照额度与
最多 18 场解说安排后，系统自动排定计划（必开场排足，再选出各件额度内可开灯
的最多可选场）；亮灯记账、实测补录/更正与重排在同一事务内生效；一旦
“已用量 + 剩余必开场预计用量”超额，照常记账、撤下旧计划并指出超额展品。

## 十进制精度修复（v1.1.0）

旧实现使用 Python/SQLite `REAL`（二进制浮点）和 `EPS=1e-9` 容差，造成两类
误判：

- `0.2500000005 + 0.75` 的十进制精确值是 `1.0000000005`，只超出额度 `1`
  共 `0.0000000005`；该差额小于 `1e-9`，被 EPS 当成可行。
- `100000000.001 + 0.003` 的十进制精确值恰好是 `100000000.004`，但 float
  求和会变成约 `100000000.00400001`，在亿级额度上产生约 `1.49e-8` 误差，
  `1e-9` 容差又不足以覆盖，导致刚好用尽额度的第二场被漏排。

现在：

1. **录入解析**：JSON 仍收发 number；自定义路由用
   `json.loads(..., parse_float=Decimal)` 保留 JSON 数字词面的十进制值。
2. **保存**：新 SQLite 库的额度、预计用量、逐笔扣量均使用 `TEXT` 保存规范
   十进制文本，不再写 `REAL`。
3. **核算**：已用量逐笔读出并用任意精度整数缩放求和；排期比较完全使用
   `Decimal`，没有 EPS。相等（刚好用尽额度）可行，严格大于才超额。
4. **查询/响应**：响应仍输出裸 JSON number（例如
   `"daily_quota":100000000.004`，不会输出字符串），同时保留可核对的十进制
   词面。
5. **旧库兼容**：启动时自动把历史 `REAL` 列事务性重建为 `TEXT`，保留原行、
   ID、计划状态和留痕记录。旧 float 经 `repr(float)` 转 Decimal，这正是升级前
   JSON API 可查到的最短十进制值；迁移后执行外键检查。

## 做成的功能

- **展品额度登记**：`POST /exhibits` 登记纸本展品当天光照额度（如 lux·h）。
- **场次安排**：`POST /sessions` 批量登记当天解说场次（累计 ≤18 场），每场含
  顺序（seq 1–18）、是否必开灯、全程亮灯对每件展品的预计用量；登记后自动排计划。
- **自动排计划**：必开场全部排入；可选场用分支限界精确求解多维背包，选出
  不超各件剩余额度的**最多**可选场次，同数量时显式按 seq 字典序优先选择顺序
  靠前的组合。
- **亮灯记账**：`POST /lighting-records`（不带 amounts）按该场**预计用量**扣账，
  该场即移出计划，并在**同一事务**内重排。
- **补录/更正实测**：同一场再次登记（带 amounts）时，**最新读数替换原扣量**；
  旧记录留痕（active=0）不再计入，可审计；更正与重排同一事务生效。
- **超额处置**：已用量 + 剩余必开场预计用量超额时，照常记账，撤下旧计划
  （plans 状态置 `withdrawn`），响应与 `GET /status` 均指出超额展品
  （含已用、必开占用、剩余额度、是否超额）；更正读数回落后自动重新排计划。
- **SQLite 持久化**：场次、亮灯记录、计划及其状态流转（active/superseded/
  withdrawn）全部落库；记账与重排同事务提交，失败整体回滚。
- **查询接口**：`GET /exhibits`、`GET /sessions`、`GET /lighting-records`、
  `GET /plan/current`、`GET /status`（当天总览）。

## 启动（Docker Compose）

```bash
docker compose up --build
```

服务监听 `8000` 端口，SQLite 数据存于命名卷 `exhibition-data`（容器内
`/data/exhibition.db`，可用环境变量 `APP_DB` 改路径）。升级镜像后继续使用原
命名卷时，服务启动会自动迁移其中的旧 `REAL` 库。

本地无 Docker 时也可直接运行：

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000        # 数据默认落 ./data/exhibition.db
```

## 在 /docs 自测两个精度案例

浏览器打开 <http://127.0.0.1:8000/docs>（Swagger UI，展开接口后点
**Try it out → Execute**）。为避免重复数据，可把下面日期替换成新的日期。

### 案例 1：极小超额必须撤计划，更正回额度内后恢复

1. `POST /exhibits`：

   ```json
   {"code":"precision-a","name":"Precision A","daily_quota":1}
   ```

2. `POST /sessions?day=2026-11-26`：

   ```json
   [
     {"code":"M1","seq":1,"mandatory":true,"estimates":{"precision-a":0.25}},
     {"code":"M2","seq":2,"mandatory":true,"estimates":{"precision-a":0.75}}
   ]
   ```

   初始计划包含 M1、M2 两个必开场。

3. `POST /lighting-records?day=2026-11-26`，把 M1 实测更正为
   `0.2500000005`：

   ```json
   {"session_code":"M1","amounts":{"precision-a":0.2500000005}}
   ```

   预期：记录仍 201 记账；`usage_after.precision-a = 0.2500000005`；
   `plan_result.plan_status = "withdrawn"`、`plan = null`；
   `over_quota_exhibits` 列出 `precision-a`，因为
   `0.2500000005 + 0.75 = 1.0000000005 > 1`。`GET /plan/current` 返回 null。

4. 再更正回 `0.25`：

   ```json
   {"session_code":"M1","amounts":{"precision-a":0.25}}
   ```

   预期：`plan_status = "active"`，剩余必开场 M2 回到计划。

### 案例 2：亿级额度上刚好用尽，两场可选场都应列出

1. `POST /exhibits`：

   ```json
   {"code":"large-a","name":"Large A","daily_quota":100000000.004}
   ```

2. `POST /sessions?day=2026-11-27`：

   ```json
   [
     {"code":"O1","seq":1,"mandatory":false,"estimates":{"large-a":100000000.001}},
     {"code":"O2","seq":2,"mandatory":false,"estimates":{"large-a":0.003}}
   ]
   ```

   十进制精确用量为 `100000000.001 + 0.003 = 100000000.004`，与额度相等。
   预期计划按顺序列出 O1、O2；`GET /plan/current?day=2026-11-27` 结果相同。
   `GET /exhibits?day=2026-11-27` 的响应原文中额度仍是 JSON number
   `100000000.004`，不是字符串。

## 原有 /docs 演示流程

1. `POST /exhibits`：登记 `scroll-a`（额度 100）、`album-b`（额度 50）。
2. `POST /sessions`：用示例报文登记 5 场（S1/S2 必开，S3–S5 可选）→
   响应即初始计划：必开 S1、S2 + 可选 S3、S5（S4 因 album-b 额度不足未排入）。
3. `POST /lighting-records`：`{"session_code":"S1"}` → 按预计量扣账，
   S1 移出计划，响应内为重排后的新计划。
4. **补录/更正**：再发 `{"session_code":"S1","amounts":{"scroll-a":35,"album-b":5}}`
   → 响应中 `replaced` 为原扣量、`applied_amounts` 为最新读数，
   `plan_result` 为同事务重排结果（`GET /lighting-records` 可见旧记录留痕）。
5. **超额演示**：更正为 `{"scroll-a":95,"album-b":10}` → 已用 95 + 剩余必开
   S2 预计 20 = 115 > 100，照常记账，`plan_status=withdrawn`，
   `over_quota_exhibits` 指出 `scroll-a`；`GET /plan/current` 返回 null。
6. 更正回 `{"scroll-a":20,"album-b":10}` → 计划自动恢复；`GET /status` 看总览。

也可以用脚本一键演示同样流程：`./scripts/demo.sh`（服务需已启动）。

## 测试与交付前核对

- `pytest`：**12 项全部通过**。覆盖原有 7 项流程，以及：
  - `0.2500000005 + 0.75` 的极小超额撤计划与更正恢复；
  - `100000000.001 + 0.003 == 100000000.004` 的边界可选场组合；
  - 精确相等可行、多出最小读数单位时不漏判；
  - 新金额以 TEXT 十进制文本落库；
  - 旧 REAL SQLite 库迁移、旧记录/计划保留并可继续记账排程。
- 排期函数另做过 0–10 场、随机双额度样本的穷举对照：最大场次数和同数量时的
  seq 优先组合均与穷举最优一致。
- 已用真实 uvicorn HTTP 端口验证：`GET /docs` 返回 200，`/openapi.json`
  中金额字段 schema 为 `type: number`；上述两个精度案例的实际 HTTP 响应均符合
  预期。
- 已用仓库 `HEAD` 中的原始 `data/exhibition.db` 副本验证启动迁移和后续记账。

## 未完成项 / 说明

- 当前开发容器内没有 `docker` CLI 或 Docker/Podman 守护进程，用户命名空间也
  不可用，因此**未能在这里实际执行 `docker compose up --build`**；
  `docker-compose.yml` 已做 YAML/端口/卷配置静态核对，并用与 Dockerfile 相同的
  Python/FastAPI/uvicorn 依赖和启动命令做了等价 HTTP 自测。实际 Docker 构建/启动
  仍需在有 Docker 的环境执行一次。
- 场次暂不提供删除/改期接口；如需调整只能另起一天或更正记录。
- 额度按“业务日期”（day 参数，缺省为服务器当天）隔离场次，但展品编码目前仍
  全局唯一，沿用原实现。
- 多用户并发写依赖 SQLite 单文件事务，适合单馆单机场景；未做鉴权。
