> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 陶艺窑炉釉料跨语检索

陶艺工坊釉料库管理员处理试烧委托的釉料代号和窑温区间。服务产出带烧成温域和样片核验的替釉建议。
[请求与发布契约](docs/SPEC.md) · [规则和退化场景](docs/DEPTH.md)

## 本地演示

```sh
PYTHONPATH=src python3 -m glazebench.cli demo
python3 -m unittest
```

演示在临时数据库中执行正常决策、业务变更、退化决策与回滚。`diagnostics` 包含来源版本、过滤原因和排序证据。

## HTTP 服务

```sh
docker compose up -d --build --wait
curl http://127.0.0.1:18217/healthz
curl http://127.0.0.1:18217/routes
```

Compose 使用固定时钟的演示档案，端口只绑定本机。演示请求和变更数据位于 `sample_data/glaze_specs.json`。
决策端点是 `POST /substitute`。在本地演示中可用 `Authorization: Bearer field-demo-local`。
接入真实数据时直接启动 `python3 -m glazebench.api --db state/decisions.sqlite`，通过环境变量配置运营端与读取端身份，按《请求与发布契约》导入档案。

## 连续操作

`cli seed` 写入初始示例，`cli publish FILE` 发布增量，`cli versions` 查看切换历史。
`cli substitute FILE` 执行在线决策，`cli inspect FILE` 查看分模块证据，`cli rollback FILE` 恢复历史快照。
`FILE` 支持 `-` 作为标准输入。CLI 命令通过 `PYTHONPATH=src python3 -m glazebench.cli` 调用。

## 旧回执领料核对（M7）

试片复检停用后，从运营核对入口核查旧回执的领料结果：确认落在生效停用窑区的回执拦截领料，
窑区已查实且不在停用范围的回执正常放行（不耽误其他窑区开窑），窑区未查实的回执由系统策略
`policy.unverified_zone` 裁定（默认 `hold` 暂缓，可设 `release` 放行）。停用规则按**批次身份**
匹配，同名釉新批不会随旧批失效；晚到复检记录只作留痕，不改写回执原签试片。

```sh
PYTHONPATH=src .venv/bin/python -m glazebench.cli review sample_data/pickup_review.json
```

HTTP 入口为需运营角色的 `POST /receipt-review`（别名 `/pickup-review`、`/reconcile`）；
`POST /substitute/inspect` 收到核对形态的请求体时同样返回 `receipt_review` 报告。
旧回执、批次停用规则、窑区查实与复检记录也可随 `/publications` 发布，复用游标冲突、
历史与回滚机制。契约与原因码见 [请求与发布契约](docs/SPEC.md#旧回执领料核对m7)，
边界场景见 [业务模块与运行边界](docs/DEPTH.md)。
