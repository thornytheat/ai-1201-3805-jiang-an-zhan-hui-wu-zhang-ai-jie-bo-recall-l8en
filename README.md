> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 江岸展会无障碍接驳召回

展区接驳调度员在系统中处理含候车点、轮椅位与接续时间的展会乘车需求。停靠点、站内步行邻近与核销记录分别召回。封路或坡板故障发布后即时屏蔽候选。系统给出含可接续发车窗的接驳候选名单。

## 启动

```sh
docker compose up -d --build
docker compose exec -T app rampdispatch status
docker compose exec -T app rampdispatch demo
docker compose exec -T app pytest -q
```

本机接口 [API 文档](http://localhost:18204/docs)。服务使用一个本地 SQLite 数据库，Docker 卷 `desk-state` 保存发布和业务回执。`demo` 使用临时库执行开库、提交、变更、复查和切换五步，打印 JSON。演示数据的业务时钟为 2030 年 6 月 5 日。

## 操作

```sh
docker compose exec -T app rampdispatch plan-transfer --from sample_data/first-shuttle-request.json --groups shuttle-desk
docker compose exec -T app rampdispatch history
docker compose exec -T app rampdispatch publish --from sample_data/shuttle-change-notice.json
docker compose exec -T app rampdispatch switch --generation 1 --cursor 2
```

`publish` 接受 `--from -` 读取标准输入。退出码 2 表示业务字段无法验证，3 表示游标或幂等标记冲突，4 表示输入文件或状态库不可用。JSON 回执的主列表为 `accessible_transfers`。在已有数据的库中发布时，应先读取 `status` 并更新变更单里的 `expected_cursor`。

本地 Python 3.12 也可直接运行 `pip install -r requirements.txt`、`pip install --no-deps -e .`、`rampdispatch seed` 和 `rampdispatch demo`。默认数据库路径 `state/rampdispatch.sqlite`，可用环境变量 `APP_DB` 或 CLI `--db` 指定。

## HTTP 入口

`POST /shuttle/plan-transfer` 接收查询。读取当期回执用 `GET /shuttle/receipts/{identity}?scope=quay-expo`。写操作 `POST /shuttle/publications` 和 `POST /shuttle/edition-switch` 需要值班凭据。设置 `.env` 的 `APP_OPERATOR_TOKEN` 及授权组 `APP_OPERATOR_GROUPS` 后重建服务，传 `Authorization: Bearer <值班凭据>`。预览样例所需业务授权组为 `shuttle-desk`。

匿名查询使用 `public` 主体，只读取公开资料。`APP_READERS_JSON` 可配置令牌到 `subject` 和 `groups` 的映射。权限由服务端映射解析。值班端可固定 `at` 回放业务，普通查询由服务端取当前时间。本地 CLI 由持有数据库文件权限的操作者使用。
