# GovAgent 实验与独立评分

在仓库根目录执行 `python -m govagent demo --suite --all-modes --version 1.2` 可运行完整的离线演示矩阵。用 `--version 1.1` 或 `--version 1.3` 切换方法。五个案例由脚本规划，不适合计算模型性能。

| 资料 | 用途 |
|---|---|
| [工具定义](baselines/tool_calling_chart/tool_layer.py) | 四组共享的函数、参数校验和计算入口 |
| [系统提示](baselines/tool_calling_chart/SYSTEM_PROMPT.txt) · [规则](baselines/tool_calling_chart/REPORT_RULES.md) | 共用任务描述、统计口径、年度采集范围和回答协议 |
| [方法说明](../docs/ARCHITECTURE.md) | 实验组、版本和修订边界 |
| [离线用例](../tests/r3/r3_cases.json) | 84 个作者构造的开发案例，覆盖小样本与识别风险 |
| [运行说明](../docs/RUNNING.md) | 模型连接、输入约束、批处理和回执 |
| [分析代码](../govagent/analysis.py) | 三轮全通过率和配对分析 |

## 独立判定

生成与评分使用分离的输入。模型只接收[问题文件](../examples/questions.jsonl)中的问题，`score` 只接收独立判定。向评审提供盲化答复前，仍需核对脱敏和图表是否完整。报告的 Full 判定应由独立评审按事先确定的标准给出。内置审计或演示脚本没有权力生成评测标签。

```bash
python -m govagent score examples/verdicts.jsonl
```

[虚构判定样例](../examples/verdicts.jsonl)有 2 个题号、2 个实验组、3 次重复。完整组的第二题缺少一个有效判定，结果是 1/1，对照组为 1/2。两组共同有效的只有第一题，故 `shared` 为 1。该例仅说明分母。

每个 UTF-8 JSONL 文件只放同一套题和同一个预定比较面板。每行恰含以下字段。

| 字段 | 取值 |
|---|---|
| `version` | GovAgent 对照版本，`1.1`、`1.2` 或 `1.3`，同面板基线用同一版本标记 |
| `model` | 写作模型，建议包含精度与版本，不可混合 FP8 和 BF16 |
| `judge` | 独立评审标识。程序保留各评审结果 |
| `mode` | 首页四种模式之一。也可导入 `AgentSpec`、`CRITIC`、`Self-Refine`、`MAC-SQL`、`EduTA` 的独立结果 |
| `id` | 跨系统与三轮保持一致的题号 |
| `repeat` | 整数 1、2 或 3 |
| `full_status` | `PASS`、`CLARIFY_OK`、`FAIL`、`REVIEW`、`NE` 或 `INVALID` |

每个版本、模型、评审、系统、题号、轮次组合只能出现一次。重复判定应先在上游核对。超过三轮的结果需事先选定分析协议。

## 如何读表

1. 对同一版本、模型、评审和系统，一题必须有三次有效判定才进入分母。三次均为 `PASS` 或 `CLARIFY_OK` 才计为 All-3 Full 通过。`FAIL`、`REVIEW`、`NE` 是有效的不通过判定。缺失或 `INVALID` 排除整题。`excluded_ids` 基于文件中该组评审所见题号的并集，无法识别整份输入都没有出现的题号。
2. 每项配对以 `GovAgent_Full` 为第一组。只使用双方均满足三轮要求的题。`gap_pp` 为 100 ×（仅第一组通过数 − 仅第二组通过数）/ 共同有效题数。`individual_95_ci_pp` 为配对比例差的 Newcombe 95% 区间，未做多重比较调整。检验使用双侧精确 McNemar，假设不同题的配对独立。
3. 每个文件内按版本与写作模型分组，对不同评审的完整组对照检验合并做 Holm 校正。论文四个外部对照与两个评审对应每个题集 8 项比较。加入或缺少系统会改变比较族，请检查 `holm_family_size`。没有共同题目时差值、区间和检验值均返回 `null`，已列出的比较仍占一个校正位置。

## 适用范围

公开评分器汇总用户提供的判定。它不替代独立评审、复原真实题库或启动第三方方法。早期 EduTA 的旧题库索引、依赖私有目录的独立基线脚本和历史统计表已从当前版本移出。原始实现可在[历史提交](https://github.com/Xiaxin1235/GovAgent/tree/c877c4174feff22586444308e932022aafcb00cd)中查阅。
