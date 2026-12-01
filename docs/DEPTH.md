# 业务模块与运行边界

## 功能模块

| 模块 | 业务模块 | 功能 | 核心代码 | 单元测试 |
|---|---|---|---|---|
| M1 | glaze_notation | 解析请求、约束与可检索词 | `src/glazebench/glaze_notation/interpretation.py` | `tests/test_glaze_notation.py` |
| M2 | kiln_readings | 按发布时钟选择当前版本 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py` |
| M3 | pigment_channels | 编制候选与来源证据 | `src/glazebench/pigment_channels/ranking_signals.py` | `tests/test_pigment_channels.py` |
| M4 | firing_match | 过滤不符合执行约束的记录 | `src/glazebench/firing_match/restrictions.py` | `tests/test_firing_match.py` |
| M5 | glaze_order | 择优与明确降级 | `src/glazebench/glaze_order/ordering.py` | `tests/test_glaze_order.py` |
| M6 | tile_trial | 产出操作回执并汇总 | `src/glazebench/tile_trial/outcome.py` | `tests/test_tile_trial.py` |
| M7 | receipt_review | 旧回执在试片复检停用后的领料核对与系统裁定 | `src/glazebench/receipt_review/adjudication.py` | `tests/test_receipt_review.py` |

## 退化边界

| 边界 | 输入 | 风险 | 处理 | 代码位置 | 测试 |
|---|---|---|---|---|---|
| TRAP-45 | 组合字符、全角符号与 Emoji 混排 | 重写前后无法定位原文 | 保留原文 Unicode 区间 | `src/glazebench/glaze_notation/service.py` | `tests/test_glaze_notation.py::TestRequest::test_unicode_offsets` |
| TRAP-42 | 未来记录已到达但还未生效 | 提前参与结果 | 在读视图和候选来源按事件时间裁剪 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py::TestEdition::test_future_record_is_absent_at_query_time` |
| TRAP-26 | 旧游标与新游标竞争发布 | 覆盖当班变更 | 事务内对比游标并拒绝旧写入 | `src/glazebench/kiln_readings/service.py` | `tests/test_kiln_readings.py::TestEdition::test_stale_publication_is_rejected` |
| TRAP-54 | 规则或档案切换后复用旧检索结果 | 用旧来源生成新回执 | 当前来源摘要与可见列表共同标识，发布和回滚重算 | `src/glazebench/kiln_readings/selection.py` | `tests/test_kiln_readings.py::TestEdition::test_version_replay_restores_old_index` |
| TRAP-43 | 召回源空集 | 除零或误发一个兜底条目 | 明确零覆盖与空召回 | `src/glazebench/pigment_channels/service.py` | `tests/test_pigment_channels.py::TestCandidate::test_empty_corpus_remains_defined` |
| TRAP-23 | 临时限制结束时刻 | 相邻窗口被重复禁用 | 使用半开窗口 | `src/glazebench/firing_match/contracts.py` | `tests/test_firing_match.py::TestGate::test_half_open_control_window` |
| TRAP-19 | 全局和单记录限制同时命中 | 规则顺序改变处理结果 | 统一按阶段过滤并对结果归因 | `src/glazebench/firing_match/service.py` | `tests/test_firing_match.py::TestGate::test_overlapping_rules_are_order_independent` |
| TRAP-53 | 长短和空查询混合批请求 | 候选统计相互影响 | 独立计算候选和排序证据 | `src/glazebench/tile_trial/service.py` | `tests/test_tile_trial.py::TestWorkflow::test_online_and_separate_batch_agree` |
| TRAP-61 | 同批旧回执部分没留窑区，全部暂扣会耽误其他窑区开窑 | 一刀切暂扣放行错误或漏追 | 已查实且不在停用窑区的回执正常放行，仅命中停用窑区者拦截 | `src/glazebench/receipt_review/adjudication.py` | `tests/test_receipt_review.py::TestAdjudicationRules::test_sample_scenario_matches_every_business_outcome` |
| TRAP-62 | 窑区没查实的旧单是否暂缓没有人工口径 | 操作员临时决定导致尺度不一 | 系统策略 `pickup_review.unverified_zone` 裁定：默认 `hold`，可配置 `release`，请求覆盖并记录来源 | `src/glazebench/receipt_review/contracts.py` | `tests/test_receipt_review.py::TestAdjudicationRules::test_policy_comes_from_published_config_and_request_wins` |
| TRAP-63 | 批次停用生效后，确认落在停用窑区的旧回执仍领料 | 追回旧单失败、停用窑区继续出料 | 半开窗口 `[begin, until)` 内且窑区命中即 `pickup-blocked`；整批停用规则连未知窑区一并拦截 | `src/glazebench/receipt_review/adjudication.py` | `tests/test_receipt_review.py::TestAdjudicationRules::test_half_open_stop_window` |
| TRAP-64 | 停用规则更新后，同名釉新批被旧批规则连带失效 | 新批正常生产被误扣 | 规则按批次身份 `batch` 匹配，釉名仅作备注；规则发布替换/继承与回滚快照重算 | `src/glazebench/receipt_review/contracts.py` | `tests/test_receipt_review.py::TestReviewPublicationLedger::test_rule_update_and_rollback_replay` |
| TRAP-65 | 晚到复检记录携带新试片，覆盖旧回执原签试片 | 回执证据被事后改写、责任无法追溯 | 回执 `original_tile` 冻结；复检记录按 `seen<=at` 裁剪且只进证据区，不变更原试片 | `src/glazebench/receipt_review/adjudication.py` | `tests/test_receipt_review.py::TestAdjudicationRules::test_late_reinspection_never_rewrites_original_tile` |
| TRAP-66 | 核对走现有运营入口但数据来自新版本发布 | 未来发布提前参与、读取端越权 | `inspect` 识别核对请求并复用同一帧时钟；`/receipt-review` 仅运营角色；帧按 `at` 裁剪发布 | `src/glazebench/engine.py` | `tests/test_receipt_review.py::TestReviewHttp::test_http_review_route_auth_and_payload` |

运营员可使用 inspect 查看切换前后的诊断。人工处理、禁售和权限缺失由服务使用同一套查询链路产生。

M7 旧回执领料核对复用 M2 的发布帧与游标账本：`receipts`、`batch_stops`、`zone_checks`、`reinspections`
是随发布版本保存的集合，可经 `POST /publications` 增量/全量更新并随回滚恢复；
核对报告携带 `cursor`、`generation`、`edition_digest` 与 `invariants`，
CLI 示例：`.venv/bin/python -m glazebench.cli review sample_data/pickup_review.json`。
