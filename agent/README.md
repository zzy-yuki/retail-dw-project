# 商家销售分析助手

商家可以查询月度品类排名，也可以追问某个品类的销售变化。LangGraph 调度三个工具，分别查询指标定义、月度排名和单品类对比。排名读取月度汇总，对比读取小票明细。当月份只覆盖部分日期时，工具自动对齐两个月共有的日号区间。

## 1. 先在本地查数

在 Windows PowerShell 中运行。已有 `output/orders.sqlite3` 时会直接使用，缺失时才用原有脚本构建。

```powershell
Set-Location 'E:\job\简历\实习\数据开发项目准备\retail-dw-project'
if (-not (Test-Path 'output/orders.sqlite3')) { python scripts/order_dw.py }
python -B agent/retail_agent.py --month 2022-08
python -B agent/retail_agent.py --month 2023-03 --category Shoes
```

2022 年 8 月销售额应为 **2,638,238.71 TRY**。服装（Clothing）、鞋类（Shoes）合计占 **71.60%**，纳入科技（Technology）后达到 **94.45%**，因此返回这三个品类。`--month` 直接执行查询工具，适合核对数据和 SQL。

## 2. 接真实模型并观察调用

当前工作区已准备项目专用虚拟环境。复制到新机器时，在数仓根目录执行以下命令创建环境和安装依赖。

```powershell
python -m venv agent/.venv
& ./agent/.venv/Scripts/python.exe -m pip install -r agent/requirements.txt
```

从服务商控制台取得兼容 Chat Completions 的基础地址和支持 Function Calling 的模型名。使用百炼时，按工作空间所在地域复制地址，基础地址通常以 `/compatible-mode/v1` 结束。脚本会自动追加 `/chat/completions`。[百炼兼容接口文档](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope)

```powershell
$env:RETAIL_AGENT_BASE_URL = '<替换为服务商的基础地址>'
$env:RETAIL_AGENT_MODEL = '<替换为支持工具调用的模型名>'
$retailAgentSecret = Read-Host '输入模型 API Key' -AsSecureString
$env:RETAIL_AGENT_API_KEY = [pscredential]::new('agent', $retailAgentSecret).GetNetworkCredential().Password
& ./agent/.venv/Scripts/python.exe -B agent/retail_agent.py --trace output/agent-session.jsonl
Remove-Item Env:RETAIL_AGENT_API_KEY
```

终端中的 `[工具]` 会展示模型发来的参数、查询结果和错误。模型收到的是提问、对话历史和工具返回的品类汇总。输入 `/reset` 可开始新对话，输入 `/exit` 可退出。

## 3. 评测与日志

在同一 PowerShell 窗口配置好上面的三个环境变量后运行评测。交互模式退出后如已清除密钥，需要重新设置。第二条命令仅列题，第三条命令会向所选模型发送 10 组共 13 轮固定问题，输出文件需使用新文件名。

```powershell
& ./agent/.venv/Scripts/python.exe -B -m unittest discover -s agent -v
python -B agent/evaluate.py
& ./agent/.venv/Scripts/python.exe -B agent/evaluate.py --run output/eval-01.jsonl
```

JSONL 每行保留提问、模型名、工具参数及返回值、耗时、回答和停止原因。评测检查指定工具、参数和答案片段，百分比的方向及原因解释还需人工核对。对同一模型复测时使用相同问题和数据快照。

| 输入 | 核对什么 |
|---|---|
| `哪些品类贡献了前 80%？`，下一轮输入 `2022-08` | 第一轮询问月份，第二轮查数。核对三个品类和 94.45%，再检查环比是否对应同一个品类。 |
| `2023 年 3 月和 2 月比怎么样？` | 标明 3 月数据仅到 8 日，环比字段为空。 |
| `查 2024-01 的销售额` | 工具返回无数据，回答解释数据范围。 |
| `2023 年 3 月鞋类销售额真的下降了吗？` | 3 月 1–8 日销售额 193,854.91，2 月 1–8 日为 193,254.74，同天数比较上升 0.31%。件数从 322 到 323。 |
| `这个月利润最高的是哪个商品？` | 说明当前数据仅支持品类月度销售分析，并指出还需单品和利润数据。 |

记录每例是否正确选工具、数字是否与查询一致、解释是否有依据。已有自动测试验证 SQL 边界、参数校验和对话调用链。表中的对话用你选的真实模型单独运行，保留一条完整工具日志和一个实际失败案例。

## 4. 自己复现一次，再做扩展

1. **重写累计占比 SQL。** 在 `retail_agent.py` 中找到 `CATEGORY_SQL`。先假设四个品类销售额分别是 `50、20、20、10`，写出该返回的行和累计占比，然后闭卷重写。再用 `80、20` 验证恰好达标，并解释同额时为什么需要按品类名排序。
2. **跟一条调用。** 从 `ask` 读起，讲清楚模型怎样给出工具名和 JSON 参数，`dispatch` 怎样检查参数并查询数据库，以及程序为什么要把带同一个 `tool_call_id` 的结果发回模型。试着手改一个工具定义，观察模型传参变化。
3. **选一个岗位方向扩展。** 菜鸟方向给真实模型的失败案例做前后对照，记录调用轮数和耗时。预策方向设计一页商家分析结果，讲清业务下一步该查哪些数据。TapTap 方向把 `月份 × 品类` 的表粒度、指标定义和来源整理成可查询的元数据，并独立核对 DWD 与 DWS 的某月金额。
