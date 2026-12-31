# 里程碑拆解与 DAG 依赖说明

本任务的 Ultra Long Horizon 难度来自阶段间状态耦合：去重与水线记账是事件时间排序日志的前置；取消/改线补偿依赖日志重放；车辆容量、线路配额与 depends_on 依赖推进又建立在补偿后的波次状态之上；最终 checkpoint 崩溃恢复与性能优化必须保证前序全部语义不变。

## DAG 拓扑顺序

`M1 -> M2 -> M3 -> M4 -> M5`（依赖边：M2<-M1；M3<-M1,M2；M4<-M2,M3；M5<-M3,M4；经 Kahn 算法校验无环，见 `tools/verify_milestones.py`）

## 各里程碑与检查点

### M1 摄入规范化：事件去重与水位线迟到统计
- 前置依赖：无
- 交付物：seen event_id 集合；单调 max_event_time 与 late_event_count 统计
- 检查点 CP1：重复 event_id 不重复计入 applied_event_count，late_event_count 与 oracle 完全一致
- 验证过滤器：`pytest tests/test_outputs.py -k "test_exact_match_hidden_seeds or test_duplicate_and_replay_idempotency"`
- 成本字段：预计步骤 10，预计 token 3200

### M2 事件时间重排日志与配置不可变隔离
- 前置依赖：M1
- 交付物：按 (event_time, 到达序号) 排序的重放日志；不修改输入 config 的线路/状态副本
- 检查点 CP2：乱序到达重放结果与事件时间顺序一致，且未修改外部 config
- 验证过滤器：`pytest tests/test_outputs.py -k "test_out_of_order_invariance_and_late_events"`
- 成本字段：预计步骤 14，预计 token 4600

### M3 迟到补偿、取消/改线幂等与已发运封存
- 前置依赖：M1, M2
- 交付物：assign/cancel_wave/reroute 补偿状态机；sealed 已发运波次不可变保护；运单跨波次唯一归属
- 检查点 CP3：批次重放与前缀重放幂等，已发运波次不受后续取消/改线/加单影响
- 验证过滤器：`pytest tests/test_outputs.py -k "test_duplicate_and_replay_idempotency"`
- 成本字段：预计步骤 16，预计 token 5400

### M4 车辆容量、线路配额与波次 DAG 依赖发运推进
- 前置依赖：M2, M3
- 交付物：(ready_since, wave_id) 优先级 sweep；容量/线路配额/depends_on 三重门禁
- 检查点 CP4：所有已发运波次不超车辆容量与线路配额，且前置依赖均已发运
- 验证过滤器：`pytest tests/test_outputs.py -k "test_capacity_route_quota_and_dag_constraints"`
- 成本字段：预计步骤 18，预计 token 6100

### M5 断点快照恢复一致性与 5 万事件性能达标
- 前置依赖：M3, M4
- 交付物：完整可 JSON 序列化 snapshot/restore；CLI --stop-after/--resume-from 崩溃恢复；50k 事件 5 秒内完成
- 检查点 CP5：分段快照恢复与 CLI 中断续跑结果等于不间断基线，50k 事件低于 5 秒
- 验证过滤器：`pytest tests/test_outputs.py -k "test_checkpoint_restore_equivalence_and_cli or test_scale_50k_events_performance"`
- 成本字段：预计步骤 20，预计 token 6800

## 机器校验

运行 `python tools/verify_milestones.py` 校验 DAG 无环与拓扑序；加 `--workspace <候选目录> --output verification/milestone_verification.json` 可在真实执行各检查点时记录 UTC 时间戳（started_at/finished_at）、等待时长（wait_duration_sec）、步骤与近似 token 成本字段。
