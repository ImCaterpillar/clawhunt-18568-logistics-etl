# 变异测试报告（Mutation Testing Report）

- 变异体总数：8；被测试套件拒绝（杀死）：8；变异得分：100.00%
- 生成时间：2026-12-31T01:33:49.541495+00:00

| 编号 | 变异体 | 业务缺陷描述 | pytest 退出码 | 失败测试数 | 是否拒绝 | 典型失败项 |
|---|---|---|---|---|---|---|
| MUT-01 | `dedup-disabled` | 关闭 event_id 幂等去重（重复事件重复计入） | 1 | 8 | 是 | `tests/test_outputs.py::test_exact_match_hidden_seeds[11]` |
| MUT-02 | `arrival-order-replay` | 事件推导退化为按到达顺序而非 event_time 排序 | 1 | 7 | 是 | `tests/test_outputs.py::test_exact_match_hidden_seeds[11]` |
| MUT-03 | `watermark-late-disabled` | 迟到事件水线判定恒为 False（late_event_count 失效） | 1 | 7 | 是 | `tests/test_outputs.py::test_exact_match_hidden_seeds[11]` |
| MUT-04 | `vehicle-capacity-bypass` | 绕过车辆装载容量上限检查 | 1 | 1 | 是 | `tests/test_outputs.py::test_tight_capacity_and_route_quota_enforced` |
| MUT-05 | `route-quota-bypass` | 绕过线路配额上限检查 | 1 | 1 | 是 | `tests/test_outputs.py::test_tight_capacity_and_route_quota_enforced` |
| MUT-06 | `dag-dependency-bypass` | 忽略波次 depends_on 前置依赖门禁 | 1 | 7 | 是 | `tests/test_outputs.py::test_exact_match_hidden_seeds[11]` |
| MUT-07 | `checkpoint-loses-dedup-set` | checkpoint 恢复时清空去重集合导致重放重复摄入 | 1 | 1 | 是 | `tests/test_outputs.py::test_checkpoint_restore_equivalence_and_cli` |
| MUT-08 | `ready-time-overwritten` | 重复 dispatch 事件覆盖首次就绪时间 ready_since | 1 | 5 | 是 | `tests/test_outputs.py::test_exact_match_hidden_seeds[11]` |

每个变异体均在独立临时工作区中仅修改 `src/pipeline.py` 的指定片段后运行完整 `tests/test_outputs.py`，退出码非 0 证明判分测试能捕获该缺陷。
