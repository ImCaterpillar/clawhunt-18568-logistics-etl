# #18568 物流调度·数据管道重构（B4 Harbor Ultra Long Horizon 任务环境）

本仓库是订单 #18568「B4 数据管道重构·物流调度」交付的 Harbor 格式超长程工程任务环境：围绕运单扫描事件流，将一套存在耦合缺陷的物流调度单体管道重构为支持去重/水位线、事件时间乱序重排、迟到补偿与已发运封存、车辆容量与线路配额及波次依赖 DAG 约束、断点 checkpoint 崩溃恢复的分阶段管道。所有代码原创、数据规则合成脱敏，授权覆盖 AI 训练、评测与改写加工。

## 目录结构
```text
instruction.md              # Harbor 任务说明（精确语义、接口契约与性能约束）
task.toml                   # Harbor 任务元数据与环境/验证器配置
environment/
  Dockerfile                # python:3.12-slim 基础镜像，仅安装 pytest，复制初始工作区
  requirements.txt          # pytest==8.3.5
  workspace/                # 候选初始工作区（src/pipeline.py 缺陷版 + data_gen.py 合成器）
solution/
  solve.sh                  # 将 reference/src 应用到 WORKSPACE/src
  reference/src/            # 参考重构实现（src/pipeline.py）
tests/
  test.sh                   # Harbor Linux 判分入口（pytest + junitxml）
  test_outputs.py           # 11 个测试项（含隐藏种子对拍、幂等、乱序、配额、恢复、5 万事件性能）
  oracle.py                 # 独立判分 oracle（不进入候选工作区）
  generator.py              # 判分专用确定性合成数据生成器
tools/
  run_local_verify.py       # Windows 本机自测：空提交失败、参考解全绿、里程碑检查点校验
  run_mutation_verify.py    # 8 个业务变异体逐个注入并验证测试拒绝
  verify_milestones.py      # DAG 无环/拓扑序校验与各里程碑检查点执行记录器
  run_model_trial.py        # 分阶段模型试做执行与记录脚本
  audit_task.py             # 反作弊审计脚本（测试泄漏/答案硬编码/伪造提交/网络凭证）
milestones.json / .md       # 5 个里程碑拆解、DAG 依赖与检查点定义
PROVENANCE_AND_LICENSE.md   # 来源追溯、合成数据声明与 AI 训练/评测授权
LICENSE                     # MIT License
verification/               # 真实生成的本地自测、变异、试做与反作弊报告（JSON/MD）
evidence/                   # 本机 pytest 与验证命令真实输出日志（.log）
```

## 一键验证命令（本机 Windows PowerShell / Linux bash 通用，仅需 Python + pytest）
```bash
# 1. 双向门禁 + 里程碑 DAG/检查点实测（自动生成 evidence/*.log 与 verification/local_verify.json）
python -X utf8 tools/run_local_verify.py

# 2. 变异测试（8 个 mutant 全部被 pytest 非零拒绝，生成 mutation_report.json / .md）
python -X utf8 tools/run_mutation_verify.py

# 3. 反作弊审计（生成 verification/anticheat_audit.json）
python -X utf8 tools/audit_task.py

# 4. 里程碑 DAG 与检查点机器校验
python -X utf8 tools/verify_milestones.py
```

## Harbor Linux 标准执行流程
在任务容器内将本仓库 `tests/` 挂载/提供在任务包根目录、`/workspace` 为候选工作区：
```bash
export WORKSPACE=/workspace
# 未执行参考解前：预期非 0 退出（空提交失败）
bash tests/test.sh || echo "initial workspace failed as expected"
# 应用参考解：将 WORKSPACE 指向目标目录后执行 solve.sh，再判分应全绿
WORKSPACE=/workspace bash solution/solve.sh
WORKSPACE=/workspace bash tests/test.sh
```

## 本机实测结果摘要（真实运行生成，详见 evidence/ 与 verification/）
- 初始未重构工作区：`pytest` 退出码 **1**（9 failed, 2 passed），证明空/未解提交不通过。
- 应用参考解后：`pytest` 退出码 **0**（**11 passed**），耗时约 1.1 秒；其中 5 万事件性能测试远低于 5 秒阈值。
- 变异测试：设计并注入 **8 个**代表性业务/配置变异体（去重失效、到达顺序重放、水位线失效、容量绕过、配额绕过、依赖绕过、checkpoint 丢失去重集、就绪时间覆盖），**8/8 全部被测试套件拒绝**（变异得分 100%）。
- 里程碑：共 **5 个**里程碑（M1→M5），DAG 经 Kahn 算法校验无环；5 个检查点全部执行通过，记录含 UTC 时间戳、等待时长与步骤/token 成本字段。
- 模型试做与反作弊审计：分阶段从初始缺陷管道推进到参考实现，记录真实 pytest 轨迹（含中途 M4 配额弱化回归 1 failed 及最终修复全绿），详见 `verification/model_trial_record.json` 与 `model_trial_retrospective.md`；反作弊审计 4 大类检查全部通过（`verification/anticheat_audit.json`）。

## 合规与授权
全部代码原创、数据由固定种子规则合成，无真实生产数据、个人隐私或有效凭证；MIT License 明确覆盖 AI 模型训练、评测与改写加工（见 `PROVENANCE_AND_LICENSE.md`）。
