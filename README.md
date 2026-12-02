# Polymarket Odds Dashboard

一个只读的 Polymarket 全市场赔率监控仪表盘，使用 Python + Streamlit。

## 功能

- 通过 Gamma API 分页扫描活跃且未关闭的市场
- 按 24 小时交易量、流动性、关键词和类别筛选
- 展示 YES / NO 结果价格及多结果市场的各 outcome 价格
- 查看市场级 best bid / best ask / spread（Gamma 提供的主要结果参考值）
- 对选中的单个市场调用 CLOB `/price` 获取各结果 token 的 BUY / SELL 报价
- 使用 SQLite 保存每次手动刷新时的本地价格快照，并绘制本地历史曲线
- 纯只读：不连接钱包、不需要私钥、不下单

## 安装

建议 Python 3.10 或更新版本。

```bash
python -m venv .venv
```

Windows:

```powershell
.venv\Scripts\activate
```

macOS / Linux:

```bash
source .venv/bin/activate
```

安装依赖：

```bash
pip install -r requirements.txt
```

## 启动

```bash
streamlit run app.py
```

浏览器打开 Streamlit 显示的本地地址，通常是 `http://localhost:8501`。

## 使用

1. 左侧选择扫描数量。第一次建议 500 或 2,500。
2. 点击“立即刷新全市场”。
3. 使用关键词、最低 24h 交易量和最低流动性筛选。
4. 选择一个市场，点击“获取此市场各结果的 CLOB 买卖报价”。
5. 每次刷新会把 Gamma outcome price 快照写入 `polymarket_odds.db`。

## API

- Gamma: `https://gamma-api.polymarket.com/markets`
- CLOB: `https://clob.polymarket.com/price`
- CLOB 历史价格接口（可扩展）: `https://clob.polymarket.com/prices-history`

## 重要说明

- `outcomePrices` 是市场结果价格参考，不等同于可立即成交的价格。
- BUY / SELL 报价是对指定 outcome token 的方向性价格。
- YES / NO 识别基于 Gamma 的 `outcomes` 标签；多结果市场按实际 outcome 标签展示。
- 本地历史曲线只包含运行本程序后、每次手动刷新时保存的快照，不是官方完整历史。
- Gamma/CLOB 是在线服务，可能发生限流、字段变化或暂时不可用。
- 本程序只发起公开 GET 请求；没有交易、钱包或密钥功能。
