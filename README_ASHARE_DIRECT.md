# A 股直连增强版说明

本文件说明当前新版本的 **A 股直连增强第二阶段**。系统没有把 `a-stock-data Skill` 整段塞进 Agent prompt，而是把其中可稳定调用的数据函数工程化迁移到工具层和数据层：

```text
a-stock-data Skill 数据函数
-> data_provider/ashare_direct_adapter.py
-> DataFetcherManager.fundamental_context
-> src/agent/tools/ashare_tools.py
-> AI 分析、报告、问股工具
```

启动方式仍和原来一样：

```bash
python main.py --serve-only --host 127.0.0.1 --port 8000
```

当前你的环境可用：

```bash
/opt/anaconda3/envs/MLtest1/bin/python main.py --serve-only --host 127.0.0.1 --port 8000
```

## 已接入能力

当前 `AShareDirectAdapter` 已覆盖：

| 能力 | 数据源 | 接入方式 |
| --- | --- | --- |
| 实时估值 PE/PB/市值/换手率/涨跌停 | 腾讯财经 | 默认上下文 + 工具 |
| 东财个股基本面 | 东方财富 push2 | 默认上下文 + 工具 |
| 一致预期 EPS | 同花顺 basic | 默认上下文 + 工具 |
| 个股研报摘要 | 东方财富 reportapi | 默认上下文 + 工具 |
| 行业研报摘要 | 东方财富 reportapi | 工具 |
| 研报 PDF 下载 | 东方财富 PDF | adapter 按需调用 |
| 所属行业/概念/地域板块 | 东方财富 slist | 默认上下文 + 工具 |
| 120 日日级资金流 | 东方财富 push2his | 默认上下文 + 工具 |
| 分钟级资金流 | 东方财富 push2 | 默认上下文 |
| 龙虎榜席位 | 东方财富 datacenter | 默认上下文 + 工具 |
| 全市场龙虎榜 | 东方财富 datacenter | 工具 |
| 限售解禁 | 东方财富 datacenter | 默认上下文 + 工具 |
| 融资融券 | 东方财富 datacenter | 默认上下文 + 工具 |
| 大宗交易 | 东方财富 datacenter | 默认上下文 + 工具 |
| 股东户数变化 | 东方财富 datacenter | 默认上下文 + 工具 |
| 分红送转 | 东方财富 datacenter | 默认上下文 + 工具 |
| 个股新闻 | 东方财富 search | 默认上下文 + 工具 |
| 7x24 全球资讯 | 东方财富 np-weblist | 工具 |
| 财报三表 | 新浪财经 | 默认收入表 + 工具可查三表 |
| 巨潮公告 | cninfo 动态 orgId | 默认上下文 + 工具 |
| 同花顺热点题材归因 | 同花顺热点 | 工具 |
| 北向分钟资金 | 同花顺 hsgtApi | 工具 |
| 行业板块排名 | 东方财富 clist | 工具 |
| 百度带 MA K 线 | 百度股市通 | adapter 按需调用 |
| iwencai 语义搜索 | iwencai OpenAPI | 配置 key 后工具可用 |

所有新增能力都 fail-open：接口失败、超时、无数据或非 A 股个股时，不中断原有分析。

## Agent 工具

新增/增强的 A 股工具包括：

```text
get_research_reports
get_valuation_forecast
get_capital_flow_detail
get_dragon_tiger_detail
get_lockup_risk
get_holder_changes
get_theme_boards
get_realtime_valuation
get_stock_info_direct
get_margin_trading
get_block_trades
get_dividend_history
get_announcements
get_stock_news
get_financial_statement
get_industry_reports
get_hot_reasons
get_northbound_realtime
get_industry_comparison
get_daily_dragon_tiger
get_global_news
iwencai_search
```

## 配置

`.env.example` 已包含相关配置：

```env
ASHARE_DIRECT_ENABLED=true
ASHARE_DIRECT_EASTMONEY_MIN_INTERVAL=1.2
ASHARE_DIRECT_TIMEOUT_SECONDS=10
ASHARE_DIRECT_REPORTS_MAX_PAGES=1
ASHARE_DIRECT_DEEP_RESEARCH_ENABLED=false

# 可选：问财语义搜索
IWENCAI_API_KEY=
IWENCAI_BASE_URL=https://openapi.iwencai.com
```

第二阶段接口更多，东方财富请求又必须串行限流。若希望普通分析尽量拉完整上下文，建议把基本面阶段预算调高：

```env
FUNDAMENTAL_STAGE_TIMEOUT_SECONDS=35
```

## 风控边界

- 东方财富相关接口统一串行限流，默认最小间隔 `1.2s`。
- `iwencai_search` 只有配置 `IWENCAI_API_KEY` 后可用。
- PDF 下载是重操作，不放进默认分析上下文。
- 全市场龙虎榜、行业排名、北向资金、热点题材等市场级接口作为 Agent 工具按需调用。
- 港股、美股、ETF 等不走 A 股直连增强。

## 验证

推荐验证命令：

```bash
/opt/anaconda3/envs/MLtest1/bin/python -m py_compile \
  data_provider/ashare_direct_adapter.py \
  data_provider/base.py \
  src/agent/tools/ashare_tools.py

/opt/anaconda3/envs/MLtest1/bin/python -m pytest \
  tests/test_ashare_direct_adapter.py \
  tests/test_ashare_agent_tools.py
```

对中国西电 `601179.SH` 的 smoke test 可直接调用 adapter，确认 EPS、研报、板块、解禁、股东户数、龙虎榜、资金流、两融、大宗、公告、新闻等接口当前是否可用。
