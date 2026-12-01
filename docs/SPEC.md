# 江岸展会无障碍接驳召回的请求和发布契约

## plan-transfer 请求字段

| 字段 | 类型 | 样例 |
|---|---|---|
| `venue` | 业务范围编码，补问可省略 | `quay-expo` |
| `subject` | 稳定业务主体编码 | `preview-operator` |
| `text` | 查询原文，最多 1000 字符 | `ramp` |
| `at` | 含时区偏移的时间，仅值班回放使用 | `2030-06-05T14:00:00Z` |
| `request_id` | 当期幂等键，可选 | `desk-preview` |
| `conversation` | 连续咨询会话编码，可选 | `chat-01` |
| `limit` | 1 到 30 条 | `3` |

`facts` 接受下表字段，数字必须有限，时间统一转为 UTC。`!` 或 `-` 可在单独的检索词前表示排除。普通查询的业务时点由服务器确定。

| 业务字段 | 类型 | 示例 |
|---|---|---|
| `stop` | `text` | `"ferry-gate"` |
| `max_walk` | `number` | `175` |
| `wheelchairs` | `number` | `2` |
| `connect_by` | `time` | `"2030-06-05T15:45:00Z"` |

## 状态与生效

`publication` 唯一标记一张变更单，`expected_cursor` 是发单时查询到的记录游标。`changes` 包含 `put` 和 `delete` 操作。`shuttle` 是主记录类型，属性明细可查看 `sample_data/shuttle-opening.json`。`alias` 指向主记录，`signal` 保存上游观测，`block` 保存独立运行禁用。一个变更单内同一记录只接受一次。非法普通录入按行隔离，破损停用命令使整张变更单回滚。

发布和代际切换串行提交。`generation` 表示被读到的目录，`cursor` 表示最近成功的目录写操作。切换旧代际时当前停用登记仍然生效。`valid_from` 包含起始时点，`valid_until` 到达即失效。读取方先锁定一个发布视图，再沿检索、资质判断、结果编排及回执写入传递版本。

## 结果

正常动作 `propose-ramp-transfer` 会返回 `accessible_transfers` 及入选来源。无法自动裁决时返回 `request-accessible-assistance`，`reasons` 按业务拒绝原因汇总。回执绑定主体、即时授权组和发布游标，重试相同幂等键可凭回执复现当期决策。`as_of` 为决策时点，`decision_window` 列明复核截止时点。授权变化、运行禁用生效或回执到期后，重新查询需要使用新的幂等键。

值班签收可调用 `POST /shuttle/receipts/{identity}/confirm-boarding?scope=quay-expo`，请求体为 `{"choice":"候选标识"}`。调用者须具备当期回执的主体和授权组。服务保存首次签收时间、回执版本及业务证据。

## 补问接续

携带 `conversation` 的请求会写入按乘客隔离的问答历史，并接续上一问给出当期可登车清单。步行邻近、历史核销和标牌文本三路召回不变，接续只决定请求落在哪个目的地、沿用哪些已核验事实。

- 省略 `venue` 时沿用该会话当前目的地和上一轮的 `facts`，请求内显式事实覆盖继承值（如只收紧 `max_walk` 的「少走一点」）；上一问文本并入标牌文本召回。无可继承记录时省略目的地返回 `destination_required_for_followup`。
- 显式 `venue` 与当前目的地相同视为同馆补问；不同则视为乘客已确认改去新馆：旧馆的候车点、轮椅位等上下文一律不带入，名单只含新馆班次。
- 候车点变更只通过 `facts.stop` 表达。即使候车点与某场馆同名，单给一个馆名也只换候车点，不会被当成改目的地；目的地只能由 `venue` 字段确认。
- 问答历史按 `conversation`、主体和即时授权组隔离，不同乘客或展区的记录不得串用。回执的 `retrieval.followup` 标明本次接续了哪些内容。
- 原回执仍有效时，凭相同 `request_id` 和相同请求体重试返回原名单，即使会话目的地此后已变更；授权变化、运行禁用生效或回执到期后仍需新的幂等键。
