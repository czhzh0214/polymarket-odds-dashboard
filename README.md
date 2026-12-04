# Polymarket 黄金六组采集器

## 连接方式
使用 Polymarket 官方公开只读接口：
- Gamma: https://gamma-api.polymarket.com
- CLOB: https://clob.polymarket.com

读取公开市场数据不需要 API Key、钱包或私钥。用户之前给出的官方文档/API 域名足够进行只读连接。

## 六组数据
1. 黄金 15 分钟涨跌
2. 黄金每日涨跌
3. XAUUSD 2026 年 12 月目标价梯级
4. GC 黄金 2026 年 12 月目标价梯级
5. XAUUSD 11 月 30 日周度目标价第一次快照
6. 同一周度市场第二次独立快照

每行保存目标价、Gamma YES 概率、市场 ID、采集时间和原始市场字段。CLOB midpoint 只做交叉核验，不覆盖 Gamma 概率。周度 first/second 使用追加写入，保留独立时间戳。

## 安装运行
```bash
pip install -r requirements.txt
streamlit run app.py
```

先点击接口连通性测试；再分别搜索并人工确认五个事件（第 5、6 组共用一个周度事件）。绑定写入 SQLite，重启后保留。

## 准确性保护
- `outcomes` 与 `outcomePrices` 按同一索引配对。
- V1 使用 `clobTokenIds`；V2 使用 `positionIds`，依据 `version` 决定。
- 只接受唯一 YES/UP/HIGHER/TRUE 结果；无法唯一确认就不保存。
- 目标价优先使用结构化阈值字段；无法提取时拒绝保存，不把年份/日期当目标价。
- 一批数据只要任一档缺少目标价或概率，整批拒绝保存。
- 历史数据使用 SQLite WAL + append-only INSERT。

## 重要说明
本构建环境无法解析 Polymarket API 域名，因此无法代替用户部署环境完成在线端到端验收。首次绑定时请在有网络的 Colab/电脑运行接口测试，并对照 Polymarket 页面确认市场。15 分钟/每日新一期市场需要重新搜索并确认新事件；本版不会在未经确认时擅自切换到相似事件，避免错误市场造成错误数据。
