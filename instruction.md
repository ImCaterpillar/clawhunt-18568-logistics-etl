# 物流调度·数据管道重构（Logistics Dispatch Pipeline Refactoring）

你在一个区域分拨中心负责调度数据管道重构。现有单体管道位于工作区的 `src/pipeline.py`（缺陷实现见源码注释与行为表现），合成事件由 `data_gen.py` 生成。**你的任务是在保持公共接口不变的前提下，将 `src/pipeline.py` 重构为幂等、确定性、可断点恢复的 staged 数据管道**，使其满足下方精确语义与性能约束。

## 工作区与运行约束
- 只修改工作区内 `src/` 下的代码（可增加 `src/` 内子模块），不得依赖外网、外部数据库、API 凭证或绝对路径文件。
- 测试通过环境变量 `WORKSPACE`（或当前目录）定位你的工作区，运行 `python -m pytest tests/test_outputs.py` 判分。
- 禁止使用真实生产数据或个人信息；所有测试数据均为规则合成数据。

## 公共接口契约
在 `src/pipeline.py` 中提供：
- `Pipeline(config: dict)`：
  - `.process(events: list[dict]) -> None`：摄入一批到达事件（可重复调用、可重放）。
  - `.snapshot() -> dict`：返回可 JSON 序列化的完整检查点状态。
  - `.restore(snapshot: dict) -> None`：从检查点恢复内部状态。
  - `.result() -> dict`：返回确定性的调度汇总。
- 命令行入口：`python -m src.pipeline --events ev.jsonl --config cfg.json --output out.json [--checkpoint-dir DIR --stop-after N] [--resume-from CKPT.json --resume-after K]`。
  - `--stop-after N`：仅处理前 N 条流事件，将 checkpoint 写入 `DIR/ckpt.json`，不输出最终结果（可写部分占位文件）。
  - `--resume-from CKPT.json --resume-after K`：从检查点恢复，跳过事件文件前 K 条，处理剩余事件并输出与不间断运行完全一致的结果。

## 配置与事件模型
`config` 字段：
- `waves`: 列表，每项含 `wave_id`、`vehicle_id`、`route_id`、`hub_id`、`depends_on`（前置波次 ID 列表，构成 DAG）。
- `vehicles`: 映射 `vehicle_id -> {"capacity": int}`。
- `route_quota`: 映射 `route_id -> 该线路所有已发运波次重量之和的上限`。
- `watermark_delay`: 整数，水线延迟 D。

事件字段：`event_id`（全局唯一去重键）、`event_time`（整数时间戳）、`type`（`assign` / `cancel_wave` / `reroute` / `dispatch`）、`wave_id`；`assign` 另含 `waybill_id`、`weight`；`reroute` 另含 `new_route_id`。

## 精确处理语义
1. **去重与水线**：按到达顺序处理输入流。第一次见到 `event_id` 时接受该事件；重复 `event_id` 直接忽略（幂等）。维护已接受事件的 `max_event_time`；若某新接受事件的 `event_time < max_event_time - watermark_delay`（以该事件发生前的 `max_event_time` 判断），计入 `late_event_count`；随后用该事件时间更新 `max_event_time`（单调不减）。迟到事件**仍需补偿应用**，不丢弃。
   - `applied_event_count` = 去重后接受的事件总数。
2. **事件时间重排**：状态推导基于已接受事件按 `(event_time, 首次到达序号)` 升序排序后的日志重放（而非到达顺序）。
3. **波次状态机**（初始未发运、未取消、线路为 config 中 `route_id`）：
   - 波次一旦成功发运即**封存（sealed）**：之后针对该波次的 `assign` / `cancel_wave` / `reroute` 不再改变其已发运内容（幂等且不可变）。
   - `assign`（未发运且未取消）：将运单 `waybill_id` 重量记入该波次；若该运单此前在未发运的另一波次中，先从原波次移除。
   - `cancel_wave`（未发运）：标记取消、清空已分配运单、清除就绪状态。
   - `reroute`（未发运且未取消）：更新波次当前线路为 `new_route_id`（不得修改输入 `config` 原对象）。
   - `dispatch`（未发运且未取消）：若尚未就绪，记录 `ready_since = event_time`（首次 dispatch 的就绪时间，后续 dispatch 不覆盖），随后尝试推进可发运波次。
4. **发运推进（sweep）**：每次 `dispatch` 事件后以及日志重放结束时执行推进：将未发运、未取消且已就绪的候选按 `(ready_since, wave_id)` 排序，循环扫描直到一轮内无波次发运。某波次发运需同时满足：
   - `depends_on` 中所有前置波次均已发运；
   - 波次运单总重量 `total_weight <= vehicles[vehicle_id].capacity`；
   - 若当前线路在 `route_quota` 中：`同线路已发运总重量 + total_weight <= route_quota[route_id]`（配额已满则留待后续重试或保持未发运）。
   - 发运后该波次的 `dispatch_time = ready_since`。
5. **输出格式**（键与类型必须严格一致）：
   ```text
   {
     "applied_event_count": int,
     "late_event_count": int,
     "dispatched_waves": [  # 按 wave_id 升序
       {"wave_id", "vehicle_id", "route_id", "hub_id", "waybills": 升序列表, "total_weight", "dispatch_time"}
     ],
     "pending_wave_ids": [未发运 wave_id 升序，含被取消波次],
     "route_quota_used": {route_id: 已发运总重量},   # 仅含已发运线路
     "vehicle_load": {vehicle_id: 已发运总重量}       # 仅含已发运车辆
   }
   ```
6. **性能要求**：50,000 个合成事件从 `process` 到 `result` 总耗时 < 5 秒（标准单机 Python）。

建议按 `milestones.json` 中的 M1→M5 顺序分阶段重构：先建立去重/水线记账层，再实现事件时间排序日志与纯函数式状态推导，再叠加容量/线路配额/依赖 DAG 约束，最后补齐 checkpoint 序列化恢复与性能优化。
