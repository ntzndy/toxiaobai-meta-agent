# Meta 分析论文三 Agent 协作系统

这是一个可运行的 Python 命令行 MVP，按照“检索者、审稿者、写作者”三个角色组织工作。三个角色使用独立的无会话模型请求，可以分别指定模型；流程控制器只是确定性程序，不是第四个学术角色。

**本系统的终点是“通过内部投稿前审核”，不是“保证期刊中稿”。** 实际研究仍须由研究者负责研究方案、独立筛选与核对、偏倚风险、证据确定性、统计适用性及最终投稿决定。

## 1. 协作结构

```text
研究者：课题 / PICO 或 PECO / 研究方案 / 目标期刊
                         |
                      检索者
              +----------+----------+
              |                     |
       已发表 Meta 分析         候选原始研究
              |                     |
        审稿者知识库            写作者知识库
              |                     |
     全文阅读与有来源的规则     筛选 / 提取 / 人工独立核验
              |                     |
              |               统计工具 -> 初稿
              |                     |
              +---- 审稿者 <---------+
                       |
             结构化问题 / 稳定问题编号
                       |
                    写作者返修
                       |
                 再审 / 再返修
                       |
          内部通过，或停止并交由人工判断
```

检索到的综述只能成为范文或引文追踪线索，不能当作独立原始研究重复纳入统计。初筛候选不等于最终纳入；同一队列的不同报告不等于不同独立研究。

每个课题现在建立两个独立的文献目录：`knowledge_bases/reviewer/` 保存审稿者的已发表 Meta 分析范文及原始 PDF，`knowledge_bases/writer/` 保存写作者的原始研究及 PDF。SQLite 继续承担按角色分开的文本检索、引文定位和审计。**把 PDF 放入文件夹不会自动解析或更新索引**；当前仍须通过 `attach-text` 导入检查过的阅读文本。

本次真实小课题已归档 3 篇正文 PDF 及对应补充材料，位置为 `workspaces/real-mini-pilot/project/knowledge_bases/`。各角色目录的 `index.json` 记录来源、版本和文件哈希；作者稿版本在文件名及清单中明确标注。

### 检索者

- `plan-search` 可调用模型提出两套检索式，输出 `search_plan.proposed.json`，不会擅自修改已确定的研究方案。
- `search` 按 `protocol.json` 中的检索式调用 PubMed ESearch/EFetch，核验 PMID 元数据并分库。
- 保留原始检索式、数据库、UTC 执行时间、命中量、返回 ID、上限、截断和跳过记录。
- 对索引中已知的撤稿、更正及相关警示进行隔离。不是实时、全覆盖的文献诚信审计。
- 索引中的发表状态不等于知道论文的录用过程、审稿记录或期刊认可原因。

### 审稿者

- 使用 `meta_agents/skills/meta-reviewer/SKILL.md`。
- 从合法获取的范文全文中提炼规则，每条规则带论文 ID、文本块 ID、逐字原文证据和适用范围。
- 学习结果持久化为 `reviewer_learning.json`，这是外部知识积累，不是微调模型权重。
- 每条评判规则同时形成可传授的写作指导：适用范围、目标章节、具体写法建议与常见误区，并保留范文原文依据。
- 在第一稿之前将抽象经验传给写作者，不必等到审稿后才指导；每轮返修继续使用同一套经核验的经验。
- 范文偏好不能覆盖预设方案和基本方法学要求。规则只作为检查线索，不能从“已发表”推导“方法一定正确”。
- 再审时必须说明旧问题是继续存在还是已经解决，不能通过提高总分或丢掉旧问题来通过。

### 写作者

- 使用 `meta_agents/skills/meta-writer/SKILL.md`。
- 从原始研究提出筛选与提取结果，提供可定位的原文证据。
- 稿件使用锁定方案、经人工检查的输入、实际统计输出及人工质量评价记录。
- 将审稿者传授的评价经验、写作建议与自己的原始研究材料结合起来起草和返修，但不接收范文全文或原文引用。
- 每轮对每条经验记录 `applied`（已采用）、`not_applicable`（不适用）或 `blocked`（受阻），说明理由；采用时给出稿件位置，受阻时保留待解决事项。审稿者会核查实际应用，不以写作者自报采用为通过依据。
- 每轮针对上一轮的每个问题编号逐条回复，保留修改位置和未解决事项。

审稿者在评审时可以只读检查原始研究与提取结果，以便核查稿件；这不把原始研究变成范文。角色之间不是不同人的真正盲审，也不能代替独立人工评估。

### 经验传授与写作

`审稿者阅读范文 → 有来源的评判经验与写作建议 → 写作者结合原始研究及实际统计结果写作 → 记录经验应用位置 → 审稿者核查 → 返修`。

每次正式运行从已核验的 `reviewer_learning.json` 生成 `reviewer_teaching.json`，包含规则、写作指导、来源标识与适用局限，不包含范文原文引文。范文中的研究结果不能替代写作者的原始研究证据；写作建议也不能覆盖研究方案。更新经验会使旧人工确认失效。

旧版学习文件没有 `writing_guidance` 字段时，须重新运行 `learn`、检查新规则并更新人工确认；系统不会自动为旧规则编造指导内容，也不会改写已有的真实试跑记录。

## 2. 已实现与边界

| 部分 | 第一版能力 |
| --- | --- |
| Agent 接口 | 三种角色提示词、严格 JSON Schema、独立请求、按角色选择模型、经验传授与逐条应用记录 |
| 模型接口 | 支持严格结构化输出的 OpenAI Responses API 或兼容接口 |
| 知识库 | 本地 SQLite、角色隔离、全文文本块、来源说明、内容哈希 |
| 检索 | PubMed；明确记录截断；有限次网络重试 |
| 全文输入 | 研究者合法获取并检查过的 UTF-8 `.txt` / `.md` |
| 数据 | 候选筛选、提取、精确引文核验、重复研究/队列与分析组检查 |
| 统计 | 一个预设分析组；RR / OR / HR / MD；通用逆方差随机效应；PM τ²；未修正 HKSJ 95% CI |
| 输出 | 合并效应、CI、Q、I²、τ²、权重、逐一剔除点估计、森林图、逐轮稿件与审稿记录 |
| 人工关卡 | 输入指纹绑定的本地确认记录；筛选和提取要求两个不同姓名 |
| 收敛控制 | 最大轮数、无进展检测、调用次数上限、上下文长度上限、人工升级 |

**尚未实现：** 全文自动下载、PDF/OCR 与表格解析、多数据库适配、向量检索、多人授权签名、网页版、自动投稿、网络/诊断准确性/多层 Meta 分析、IPD、复杂相关效应建模、漏斗图检验、预测区间、自动生成真实 PRISMA 流程图。

知识库目前在显式上下文上限内完整传给对应角色，不做向量 RAG，也不静默丢弃超限文献。大规模项目需要分批筛选和经过覆盖率验证的检索方案。

仅支持报告了**双侧 95% Wald CI**的适用效应估计。比值效应在 log 尺度计算。不能把 HR、OR、RR 混合，也不能自动混合调整/未调整效应、不同随访点或不相容研究设计。根据显著性修改方案不属于返修。

## 3. 本机运行

推荐 Python 3.12，并使用项目虚拟环境：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
```

如果本机 pip 镜像配置失效，可以在安装命令中显式使用 `--index-url https://pypi.org/simple`，不要关闭 TLS 校验。

### 无 Key 演示

```powershell
.\.venv\Scripts\python.exe -m meta_agents demo demo-output
.\.venv\Scripts\python.exe -m meta_agents status demo-output
```

演示使用完全虚构的 2 篇范文、4 篇原始研究、模拟模型和模拟人工确认，不发出文献检索或模型请求。它会经过两轮“写作 -> 审稿”，最终状态为 `DEMO_INTERNAL_READY`，所有稿件均标注不可用作研究证据。

演示目录必须是新目录或空目录，不覆盖已有结果。再次演示请换一个目录名。停滞演示：

```powershell
.\.venv\Scripts\python.exe -m meta_agents demo demo-stalled --stall
```

预期状态为 `STALLED`，退出码为 2；这是受控停止，不是成功通过。

### 真实项目

先配置当前终端环境变量。不要把 Key 写进课题文件：

```powershell
$env:OPENAI_API_KEY = "你的 Key"
$env:META_MODEL = "你所选且支持 Responses 结构化输出的模型 ID"
$env:NCBI_EMAIL = "你的真实联系邮箱"
# 可选：分别指定三个角色的模型
# $env:RETRIEVER_MODEL = "..."
# $env:REVIEWER_MODEL = "..."
# $env:WRITER_MODEL = "..."
```

`.env.example` 只是字段说明，程序不会自动读取 `.env`。`OPENAI_BASE_URL` 可指向支持同一接口的 HTTPS 服务；不要把模型平台配置、Codex 登录状态和 API Key 当成同一件事。

1. 初始化，然后由研究者完成方案中的所有 `REQUIRES_HUMAN_INPUT` 字段。

```powershell
.\.venv\Scripts\python.exe -m meta_agents init workspaces\my-review --topic "你的具体课题"
```

2. 可选地提出检索式草案，检查后将两套检索式写入 `protocol.json`，再执行检索。

```powershell
.\.venv\Scripts\python.exe -m meta_agents plan-search workspaces\my-review
.\.venv\Scripts\python.exe -m meta_agents search workspaces\my-review
.\.venv\Scripts\python.exe -m meta_agents corpus workspaces\my-review --collection writer
```

首次正式检索前应由团队确定并记录研究方案。程序不会自行注册 PROSPERO/OSF。PubMed 单库结果不能被当成完整系统检索；其他数据库、注册平台及引文追踪目前需要人工完成，并在质量评价文件中记录。自动来源适配器仅支持 PubMed，因此暂不适合作为需要纳入大量未被 PubMed 索引文献的完整生产系统。

3. 为范文和候选原始研究附加合法全文。以下 PMID 只是命令占位示意，必须使用本项目实际已入库的 ID：

```powershell
.\.venv\Scripts\python.exe -m meta_agents attach-text workspaces\my-review --collection reviewer --paper-id "PMID:实际ID" --file "D:\papers\review.md" --access-note "出版社开放获取全文；导出后人工检查"
.\.venv\Scripts\python.exe -m meta_agents attach-text workspaces\my-review --collection writer --paper-id "PMID:实际ID" --file "D:\papers\study.md" --access-note "机构授权全文；含补充材料；人工检查"
```

附加文本的操作不证明文本真的属于该论文。研究者须核对题目、DOI、全文版本、补充材料和表格；程序只保证之后的引文能够回到导入的文本。

4. 学习范文并提出原始研究提取：

```powershell
.\.venv\Scripts\python.exe -m meta_agents learn workspaces\my-review
.\.venv\Scripts\python.exe -m meta_agents extract workspaces\my-review
```

人工检查并修正 `extraction.proposed.json`。原文定位和精确引文必须继续成立。未明确的筛选、缺失数据、不兼容的效应量及重叠队列须先解决。第一版只有一个分析组，每个纳入报告必须对应一个独立、可合并的估计；更复杂的研究请扩展模块，不要强行塞入此格式。

5. 完成 `quality_assessment.md`：记录适用工具的逐领域偏倚风险、确定性及降级理由、搜索覆盖与截断处理、全文排除理由、独立核对人员、方案偏离和期刊要求。不要只写“已评估”。

6. 输入确定之后生成确认模板：

```powershell
.\.venv\Scripts\python.exe -m meta_agents approval-template workspaces\my-review
```

由真实研究者审查 `approvals.pending.json` 中的每一关，将结果写为 `approvals.json`，记录姓名、日期、说明及必要的第二位独立检查者。程序和真实运行的 agent 不代签。

这些是本地信任记录，不是经过身份认证的电子签名。程序不能验证某个姓名是真人，也不能证明人工检查实际发生。虚构确认只在带 `SYNTHETIC_DEMO` 标记且全库均为虚构文献的演示中自动生成。

方案、文献全文、提取、范文学习结果、质量评估或检索账本发生变化，旧确认就不能继续使用。需要重新核对并重新生成模板。

7. 开始统计、写作及返修循环：

```powershell
.\.venv\Scripts\python.exe -m meta_agents run workspaces\my-review
```

## 4. 结果文件

```text
课题目录/
  protocol.json
  knowledge_bases/
    reviewer/                # 审稿者范文 PDF 及来源材料
    writer/                  # 写作者原始研究 PDF 及来源材料
  knowledge.sqlite3
  search_ledger.json
  reviewer_learning.json
  extraction.proposed.json
  quality_assessment.md
  approvals.pending.json
  approvals.json
  latest_run.json
  runs/<运行ID>/
    input_snapshot.json
    reviewer_teaching.json   # 本轮运行使用的抽象经验与写作指导包
    state.json
    analysis.json
    forest.png
    round_01/
      manuscript.md
      manuscript.json
      guidance_applications.json  # 每条经验的应用情况与稿件位置
      review.json
      response_to_reviewers.json
    round_02/...
    final_manuscript.md       # 仅内部通过时产生
    final_review.json
```

每次 `run` 新建运行目录，不覆盖之前的结果；可利用既有知识库、提取和学习结果重新运行，但暂不支持从某一失败轮的中间请求自动续跑。数值计算可复现，真实模型措辞不保证逐字相同。审计事件存入 SQLite；模型审计不记录 Key 或完整请求正文，但课题数据库、快照和稿件本身含全文和研究资料，应按机构要求保护。

## 5. 停止规则

- `INTERNAL_READY`：当前内部评审通过，检查项全通过，没有 critical/major 问题或写作者未解决项；可以仍有非阻塞的小建议。只表示内部状态。
- `NEEDS_HUMAN`：数据或确认缺失、引文无效、来源更新、评价相互矛盾、方法问题、接口问题等。
- `STALLED`：连续返修未改善未解决问题集合，默认两次未改善后停止。
- `MAX_ROUNDS`：达到轮次上限，默认 5 轮。
- `ERROR`：意外程序错误，保留已有文件，不产生“通过”的最终稿。

总分只作诊断展示，不是中稿概率，也不参与放行。上下文超限直接停止，不静默裁掉材料。真实 LLM 请求不自动重试，避免意外重复计费；单次请求超时 180 秒。`max_llm_calls` 是**每条命令调用期间**的请求上限，不是跨所有课题的费用限额。运行时不提交期刊、不发送邮件、不改研究结论来追求显著性。

## 6. 验证与扩展

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试覆盖角色隔离、经验传授及来源定位、逐条经验应用与受阻处理、证据伪造、撤稿隔离、独立研究和分析组约束、统计调用、旧确认失效、问题编号追踪、收敛和停止、模拟数据隔离及请求限制。真实 API 端到端效果需要用你的模型、合法全文及人工检查过的真实课题另行评估。

建议扩展顺序：多数据库与规范去重 -> PDF/补充表格解析和核验界面 -> 按研究设计扩展统计模块 -> 可审计的批处理检索 -> 人工审批界面与身份认证。不要先取消数据关卡来追求全自动生成。

## 7. 官方方法与接口入口

以下是维护和核对本系统时应使用的官方入口，不是“程序已逐项验证符合所有指南”的声明：

- PRISMA 2020：https://www.prisma-statement.org/prisma-2020-statement
- Cochrane Handbook，检索与筛选：https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-04
- Cochrane Handbook，Meta 分析：https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-10
- AMSTAR 2：https://amstar.ca/Amstar-2.php
- NCBI E-utilities：https://www.ncbi.nlm.nih.gov/books/NBK25501/
- statsmodels `combine_effects`：https://www.statsmodels.org/stable/generated/statsmodels.stats.meta_analysis.combine_effects.html
- OpenAI Responses：https://platform.openai.com/docs/api-reference/responses

不要从“报告清单齐全”推导“研究质量充分”，也不要从“某篇范文采用了某方法”推导“本课题必须采用该方法”。
