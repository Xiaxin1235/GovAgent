# 从工具结果到统计报告

GovAgent 研究一个具体问题。模型已经查到了统计值，最终报告能否准确交代对象、年份、统计口径和披露限制？模型自主选择工具及参数。程序根据实际产生的证据添加报告要求，并在允许的实验组检查初稿。

## 一条可追溯的执行路径

| 环节 | 代码 | 作用 |
|---|---|---|
| 入口 | [web.py](../govagent/web.py) · [__main__.py](../govagent/__main__.py) | 选择数据、版本、实验组与输入 |
| 执行 | [experiment.py](../govagent/experiment.py) · [runner.py](../govagent/runner.py) | 为每题创建独立记录，控制工具预算与一次修订机会 |
| 计算 | [tool_layer.py](../evaluation/baselines/tool_calling_chart/tool_layer.py) | 校验参数，调用共用的学校、地区、题项和图表计算器 |
| 第一层 | [contracts.py](../govagent/contracts.py) | 从工具观察提取范围、采集情况和报告要求，向启用该层的模型提供提示 |
| 证据 | [numeric_ledger.py](../govagent/numeric_ledger.py) | 保存数值、单位、字段、实体、时间和来源，标注采集缺失、歧义和图表 |
| 第二层 | [auditor.py](../govagent/auditor.py) | 检查初稿，记录违反的具体要求，必要时构造修订请求 |
| v1.3 扩展 | [regional_disclosure.py](../govagent/regional_disclosure.py) · [reporting_text.py](../govagent/reporting_text.py) | 识别小样本区域均值和披露风险，区分肯定、否定与疑问 |
| 独立评分 | [analysis.py](../govagent/analysis.py) | 汇总外部判定，输出三轮通过率、配对差和统计检验 |

初始提示从[系统提示](../evaluation/baselines/tool_calling_chart/SYSTEM_PROMPT.txt)、公开指标目录与[报告规则](../evaluation/baselines/tool_calling_chart/REPORT_RULES.md)组装。两组关闭工具反馈时保留原始工具语义。仅审计组在内部保存证据，不把报告要求附加到返回值。完整组同时启用两层。四组共用计算器，均不向规划模型提供参考答案。

## 十个工具

| 操作 | 工具 |
|---|---|
| 区域查询、比较、年度序列、两期变化 | `evaluate_region`、`compare_regions`、`region_series`、`region_change` |
| 排名 | `geographic_ranking`、`school_ranking` |
| 单校、题项、校际比较 | `evaluate_school`、`school_item`、`compare_schools` |
| 依据已有数值绘制柱状图 | `draw_chart` |

每题最多执行 8 次工具调用。并行请求逐项计数，复查也占用余额。拒绝的请求单独记入 `rejected_tool_calls`。模型轮次与工具次数分别统计，每次模型请求的输出上限是 16,384 tokens。实际服务需要支持相应上下文、函数调用和 `tool_choice`。

## 修订的边界

- 正常作答后，审计器检查所报数字、度量层级、缺失值、范围说明等要求。检测到问题时最多启动一次修订。特定的层级错配可以在额度内按已观察到的对象和指标复查一次。
- 内容修订要保留已支撑的数值，避免引入新违规，并严格减少已有违规。未获采纳时保留原答复与修订记录。通过程序审计不能证明统计结论正确。
- 从 v1.2 起，部分协议错误可使用同一次修订机会。无工具结果却声称执行时可以补查。已有证据的正文缺状态首行时，只修复首行。推断出的首行会保留 `status_header_inferred` 标记。
- v1.3 继续检查 `0 < n < 30` 的小样本提醒。对确实返回均值且该统计量的有效学校数为 1 或 2 的区域结果，另检查单校得分可能被反推的风险。单校题项、只有计数、未取得有效均值的情况不会仅凭列表长度触发这条规则。

示例中，2 所虚构学校的平均分是 57.00。v1.2 与 v1.3 都会发现脚本初稿漏了小样本提醒。v1.3 还会指出披露风险。数值并未因此改变。是否合并分组、抑制展示或暂不公开，仍需由数据负责人决定。

## 公开版与研究环境

[源码清单](../PUBLIC_SOURCE_MANIFEST.json)分别记录研究来源标识和公开文件哈希。三套方法通过同一实现中的版本开关提供，完整冻结目录和论文原始运行记录单独保存。v1.1 保留早期合约组首轮指引，v1.2 起将指引随相关工具观察提供。v1.3 是评测后的开发分支。

公开入口使用虚构数据或显式指定的只读配置。地区信息取自当前登记字典，年度未采集清单与查询视图一致，通用学校简称替代了特定学校示例。工具结果中的图表绝对路径在发送给模型前改成序号文件名。模型服务由 [backend.py](../govagent/backend.py) 接入，模型标识、服务配置和采样条件需要自行记录。以上适配使公开代码可以脱离私有目录运行。不能从公开版哈希推断它与论文冻结包逐字节相同。

历史 [EduTA](EDUTA.md) 使用类型化任务编译与程序校正，和 GovAgent 共用部分业务计算器。论文外部框架的原始部署、评审模型和真实数据不随本仓库分发。评审标签可通过[评分接口](../evaluation/README.md)单独汇总。
