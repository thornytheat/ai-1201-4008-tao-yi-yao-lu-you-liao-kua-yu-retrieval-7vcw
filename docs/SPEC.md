# 业务接口与发布契约

`POST /substitute` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /substitute/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /substitute/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。

## 旧回执领料核对（M7）

试片复检停用后，运营员通过同一套运营核对入口查询旧回执的领料结果。专用入口为
`POST /receipt-review`（别名 `/pickup-review`、`/reconcile`，均需运营角色）；
`POST /substitute/inspect` 的请求体若携带 `receipts`、`batch_stops`、`zone_checks`、
`reinspections` 或 `policy` 任一字段，也会返回 `receipt_review` 核对报告。
CLI 对应 `cli review FILE`（别名 `reconcile`、`pickup`），示例档案见
`sample_data/pickup_review.json`。

请求体字段（全部可与已发布档案混用：请求内集合优先，缺省回退到当前发布帧）：

- `at`：核对时刻（Unix 秒，默认服务时钟）。运营角色可回放任意时刻；帧按发布生效时间裁剪。
- `receipts`：旧回执，每行需要 `id`，字段含 `glaze`（釉名）、`batch`（批次身份）、
  `zone`/`kiln_zone`（可留空）、`issued_at`、`tile_ref`（原签发试片，冻结证据）。
- `batch_stops`：批次停用规则，字段含 `id`、`batch`（或 `batches` 列表；按批次身份匹配）、
  `glaze`（仅作名称备注）、`zones`（停用窑区；空列表表示整批所有窑区）、
  `begin`/`until`（半开窗口 `[begin, until)`）、`reason`。
- `zone_checks`：窑区查实记录，按 `receipt`/`receipt_id` 关联，含 `zone`、`at`、`seen`；
  只有 `seen <= at` 的记录在核对时刻可见。
- `reinspections`：晚到复检记录，按回执关联，含 `tile`、`at`、`seen`；只作留痕证据，
  永不改写回执的 `original_tile`。
- `policy.unverified_zone`：窑区未查实旧单的系统裁定，`hold`（默认，暂缓领料）或
  `release`（放行）。也可由发布帧 `config.pickup_review.unverified_zone` 提供，
  请求策略优先；报告 `policy.source` 标明 `request`/`config`/`default`。
- `reinspection`/`reinspection_stop`：复检渠道状态 `{enabled, stopped_at, reason}`，
  仅用于报告中的停用背景。

每条决策返回 `status`（`pickup-allowed`/`pickup-blocked`/`pickup-held`）、
`action`（`allow-pickup`/`deny-pickup`/`suspend-pickup`）、稳定原因码
（`deactivated-kiln-zone`、`batch-deactivated-all-zones`、`kiln-zone-unverified`、
`zone-unverified-released-by-policy`、`kiln-zone-not-deactivated`、
`stop-not-effective-at-time`、`batch-not-deactivated`）、命中的停用规则与证据。
汇总含三类计数、`orders_to_recover`（blocked+held）、窑区查实数、晚到复检数与
`invariants`（逐条决策齐套、原试片保持、晚到复检未改写、半开窗口、批次身份匹配）。

上述四类集合也可通过 `POST /publications` 的 `patch` 发布（键名
`receipts`、`batch_stops`、`zone_checks`、`reinspections`），因此游标比较、
冲突 409、发布历史与回滚重算对领料核对同样生效：停用规则更新或回滚后，
同名釉新批（不同 `batch`）始终按批次独立裁定。
