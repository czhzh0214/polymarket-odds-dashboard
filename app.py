import json
import sqlite3
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests
import streamlit as st

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
DB_PATH = "polymarket_odds.db"
PAGE_SIZE = 500
MAX_PAGES = 100
TIMEOUT = 20

st.set_page_config(
    page_title="Polymarket Odds Dashboard",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .block-container {padding-top: 1.4rem; padding-bottom: 2rem;}
    div[data-testid="stMetric"] {background: rgba(128,128,128,.07); padding: 12px 14px; border-radius: 10px;}
    .small-note {font-size: .82rem; opacity: .75;}
</style>
""", unsafe_allow_html=True)


def http_get(url, params=None):
    response = requests.get(
        url,
        params=params,
        timeout=TIMEOUT,
        headers={"User-Agent": "PolymarketOddsDashboard/1.0"},
    )
    response.raise_for_status()
    return response.json()


def parse_json_field(value, default):
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def as_float(value, default=0.0):
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def fetch_all_markets(max_markets=None, progress=None):
    """Fetch active, non-closed markets using Gamma offset pagination."""
    markets = []
    offset = 0
    pages = 0

    while pages < MAX_PAGES:
        params = {
            "active": "true",
            "closed": "false",
            "limit": PAGE_SIZE,
            "offset": offset,
            "order": "volume24hr",
            "ascending": "false",
        }
        try:
            batch = http_get(f"{GAMMA}/markets", params=params)
        except requests.HTTPError:
            # Fallback for deployments that don't accept volume24hr as an order key.
            params["order"] = "volume"
            batch = http_get(f"{GAMMA}/markets", params=params)

        if not isinstance(batch, list) or not batch:
            break

        markets.extend(batch)
        pages += 1
        if progress:
            progress(len(markets))
        if max_markets and len(markets) >= max_markets:
            markets = markets[:max_markets]
            break
        if len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
        time.sleep(0.08)

    return markets


def normalize_market(market):
    outcomes = parse_json_field(market.get("outcomes"), [])
    prices = parse_json_field(market.get("outcomePrices"), [])
    token_ids = parse_json_field(market.get("clobTokenIds"), [])

    if not isinstance(outcomes, list):
        outcomes = []
    if not isinstance(prices, list):
        prices = []
    if not isinstance(token_ids, list):
        token_ids = []

    outcome_rows = []
    for i, outcome in enumerate(outcomes):
        price = as_float(prices[i], None) if i < len(prices) else None
        token_id = str(token_ids[i]) if i < len(token_ids) and token_ids[i] else ""
        outcome_rows.append({
            "outcome": str(outcome),
            "price": price,
            "token_id": token_id,
        })

    question = market.get("question") or market.get("groupItemTitle") or "Untitled market"
    volume24 = as_float(market.get("volume24hr"), as_float(market.get("volume24hrClob"), 0))
    volume = as_float(market.get("volumeNum"), as_float(market.get("volume"), 0))
    liquidity = as_float(market.get("liquidityNum"), as_float(market.get("liquidity"), 0))

    # Gamma's bestBid/bestAsk are market-level fields. Treat them as reference
    # quotes for the primary outcome, not as quotes for every outcome.
    return {
        "id": str(market.get("id", "")),
        "question": question,
        "slug": market.get("eventSlug") or market.get("slug") or "",
        "category": market.get("category") or "",
        "active": bool(market.get("active", True)),
        "closed": bool(market.get("closed", False)),
        "volume_24h": volume24,
        "volume_total": volume,
        "liquidity": liquidity,
        "best_bid_primary": as_float(market.get("bestBid"), None),
        "best_ask_primary": as_float(market.get("bestAsk"), None),
        "spread_primary": as_float(market.get("spread"), None),
        "end_date": market.get("endDate") or market.get("endDateIso") or "",
        "outcomes": outcome_rows,
        "raw": market,
    }


def market_frame(markets):
    records = [normalize_market(m) for m in markets]
    rows = []
    for m in records:
        outcome_text = " | ".join(
            f"{o['outcome']}: {o['price']:.1%}" if o["price"] is not None
            else f"{o['outcome']}: n/a"
            for o in m["outcomes"]
        )
        yes_price = None
        no_price = None
        for o in m["outcomes"]:
            name = o["outcome"].strip().lower()
            if name in ("yes", "true"):
                yes_price = o["price"]
            elif name in ("no", "false"):
                no_price = o["price"]

        rows.append({
            "Market": m["question"],
            "Category": m["category"],
            "YES": yes_price,
            "NO": no_price,
            "Outcomes": outcome_text,
            "24h Volume ($)": m["volume_24h"],
            "Total Volume ($)": m["volume_total"],
            "Liquidity ($)": m["liquidity"],
            "Market ID": m["id"],
            "_data": m,
        })
    return pd.DataFrame(rows)


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS snapshots (
                captured_at TEXT NOT NULL,
                market_id TEXT NOT NULL,
                question TEXT NOT NULL,
                outcome TEXT NOT NULL,
                price REAL,
                token_id TEXT,
                PRIMARY KEY (captured_at, market_id, outcome)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_market ON snapshots(market_id, captured_at)")
        conn.commit()


def save_snapshots(markets):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    values = []
    for raw in markets:
        m = normalize_market(raw)
        for o in m["outcomes"]:
            if o["price"] is not None:
                values.append((now, m["id"], m["question"], o["outcome"], o["price"], o["token_id"]))
    if values:
        with sqlite3.connect(DB_PATH) as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
                values,
            )
            conn.commit()


def get_snapshot_history(market_id, outcome):
    with sqlite3.connect(DB_PATH) as conn:
        df = pd.read_sql_query(
            """SELECT captured_at, price FROM snapshots
               WHERE market_id = ? AND outcome = ?
               ORDER BY captured_at""",
            conn,
            params=(market_id, outcome),
        )
    if not df.empty:
        df["captured_at"] = pd.to_datetime(df["captured_at"], utc=True)
    return df


def clob_price(token_id, side):
    data = http_get(f"{CLOB}/price", {"token_id": token_id, "side": side})
    return as_float(data.get("price"), None)


def clob_book(token_id):
    return http_get(f"{CLOB}/book", {"token_id": token_id})


def fetch_selected_quotes(outcomes, max_workers=5):
    """Fetch BUY/SELL prices for the selected market's outcomes only."""
    tasks = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for outcome in outcomes:
            token = outcome.get("token_id")
            if not token:
                continue
            tasks[pool.submit(clob_price, token, "BUY")] = (outcome["outcome"], "BUY")
            tasks[pool.submit(clob_price, token, "SELL")] = (outcome["outcome"], "SELL")

        results = {}
        for future in as_completed(tasks):
            name, side = tasks[future]
            try:
                results[(name, side)] = future.result()
            except Exception:
                results[(name, side)] = None
    return results


def fmt_price(value):
    return "—" if value is None or pd.isna(value) else f"{value:.1%}"


init_db()

st.title("📊 Polymarket Odds Dashboard")
st.caption("全市场活跃预测市场 · 赔率与隐含概率 · 只读数据，不连接钱包、不执行交易")

with st.sidebar:
    st.header("控制面板")
    max_markets = st.selectbox(
        "扫描市场数量",
        options=[500, 1000, 2500, 5000, 10000, 0],
        index=2,
        format_func=lambda x: "全部（分页扫描）" if x == 0 else f"{x:,} 个",
        help="全部市场扫描可能需要较长时间；首次建议先扫描 2,500 个。",
    )
    min_volume = st.number_input("24 小时最低交易量（美元）", min_value=0.0, value=0.0, step=1000.0)
    min_liquidity = st.number_input("最低流动性（美元）", min_value=0.0, value=0.0, step=1000.0)
    search_text = st.text_input("搜索市场关键词")
    category_filter = st.text_input("类别筛选（可留空）")
    st.divider()
    refresh = st.button("🔄 立即刷新全市场", type="primary", use_container_width=True)
    st.caption("Gamma 市场数据会按需刷新；选中单个市场时才请求 CLOB 实时盘口。")
    st.caption("本地赔率快照保存在 polymarket_odds.db。")

if "markets_raw" not in st.session_state:
    st.session_state.markets_raw = []
    st.session_state.last_refresh = None
    st.session_state.load_error = None

if refresh or not st.session_state.markets_raw:
    status = st.empty()
    bar = st.progress(0)
    try:
        def update_progress(n):
            status.info(f"正在扫描市场……已获取 {n:,} 个")
            # Pagination progress is indeterminate; keep the progress indicator active.
            bar.progress(min(0.95, 0.1 + (n / max(max_markets or 10000, 10000)) * 0.85))
        cap = None if max_markets == 0 else int(max_markets)
        fetched = fetch_all_markets(max_markets=cap, progress=update_progress)
        st.session_state.markets_raw = fetched
        st.session_state.last_refresh = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        st.session_state.load_error = None
        save_snapshots(fetched)
        bar.progress(1.0)
        status.success(f"扫描完成：{len(fetched):,} 个市场")
        time.sleep(0.5)
        status.empty()
        bar.empty()
    except Exception as exc:
        st.session_state.load_error = str(exc)
        status.error(f"获取市场失败：{exc}")

if st.session_state.load_error:
    st.error(st.session_state.load_error)

raw_markets = st.session_state.markets_raw
if not raw_markets:
    st.info("点击左侧「立即刷新全市场」开始获取数据。")
    st.stop()

df = market_frame(raw_markets)
filtered = df.copy()
filtered = filtered[filtered["24h Volume ($)"] >= min_volume]
filtered = filtered[filtered["Liquidity ($)"] >= min_liquidity]
if search_text.strip():
    filtered = filtered[filtered["Market"].str.contains(search_text.strip(), case=False, na=False)]
if category_filter.strip():
    filtered = filtered[filtered["Category"].str.contains(category_filter.strip(), case=False, na=False)]

total_volume = df["24h Volume ($)"].sum()
total_liquidity = df["Liquidity ($)"].sum()
yesno_count = sum(
    1 for m in raw_markets
    if any(str(x).strip().lower() == "yes" for x in parse_json_field(m.get("outcomes"), []))
    and any(str(x).strip().lower() == "no" for x in parse_json_field(m.get("outcomes"), []))
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("扫描市场", f"{len(df):,}")
c2.metric("筛选结果", f"{len(filtered):,}")
c3.metric("全扫描 24h 交易量", f"${total_volume:,.0f}")
c4.metric("YES / NO 市场", f"{yesno_count:,}")
st.caption(f"最近刷新：{st.session_state.last_refresh or '未知'} · 总流动性约 ${total_liquidity:,.0f}")

st.subheader("全市场赔率列表")
sort_by = st.selectbox(
    "排序方式",
    ["24h Volume ($)", "Liquidity ($)", "Total Volume ($)"],
    index=0,
)
view = filtered.sort_values(sort_by, ascending=False).head(1000).copy()
display_cols = ["Market", "Category", "YES", "NO", "Outcomes", "24h Volume ($)", "Liquidity ($)"]
display_view = view[display_cols].copy()
for probability_col in ("YES", "NO"):
    display_view[probability_col] = display_view[probability_col] * 100
st.dataframe(
    display_view,
    use_container_width=True,
    hide_index=True,
    height=470,
    column_config={
        "YES": st.column_config.NumberColumn("YES 概率", format="%.1f%%"),
        "NO": st.column_config.NumberColumn("NO 概率", format="%.1f%%"),
        "24h Volume ($)": st.column_config.NumberColumn(format="$%.0f"),
        "Liquidity ($)": st.column_config.NumberColumn(format="$%.0f"),
    },
)
st.caption("列表中的 outcomePrices 是 Gamma 提供的市场结果价格快照，通常可作为概率参考；它不等同于可立即成交的盘口报价。")

st.divider()
st.subheader("单个市场深度分析")
if filtered.empty:
    st.warning("当前筛选条件下没有市场。请降低交易量、流动性或关键词筛选条件。")
    st.stop()

options = filtered.sort_values("24h Volume ($)", ascending=False)["Market"].tolist()
selected_question = st.selectbox("选择一个市场", options=options)
selected_row = filtered[filtered["Market"] == selected_question].iloc[0]
selected = selected_row["_data"]

left, right = st.columns([1.2, 1])
with left:
    st.markdown(f"**{selected['question']}**")
    st.write(f"类别：{selected['category'] or '未分类'}")
    st.write(f"24 小时交易量：${selected['volume_24h']:,.2f}")
    st.write(f"总交易量：${selected['volume_total']:,.2f}")
    st.write(f"流动性：${selected['liquidity']:,.2f}")
    if selected["slug"]:
        st.markdown(f"[打开 Polymarket 市场页面](https://polymarket.com/event/{selected['slug']})")
with right:
    st.markdown("**Gamma 市场级参考盘口（主要结果）**")
    bid_col, ask_col, spread_col = st.columns(3)
    bid_col.metric("Best Bid", fmt_price(selected["best_bid_primary"]))
    ask_col.metric("Best Ask", fmt_price(selected["best_ask_primary"]))
    spread_col.metric("Spread", fmt_price(selected["spread_primary"]))

st.markdown("**结果价格与 CLOB 实时报价**")
if selected["outcomes"]:
    quote_key = f"quotes_{selected['id']}"
    if st.button("获取此市场各结果的 CLOB 买卖报价"):
        with st.spinner("正在查询所选市场的 CLOB 报价……"):
            st.session_state[quote_key] = fetch_selected_quotes(selected["outcomes"])

    quotes = st.session_state.get(quote_key, {})
    quote_rows = []
    for outcome in selected["outcomes"]:
        name = outcome["outcome"]
        buy = quotes.get((name, "BUY"))
        sell = quotes.get((name, "SELL"))
        quote_rows.append({
            "结果": name,
            "Gamma 概率参考": outcome["price"] * 100 if outcome["price"] is not None else None,
            "CLOB BUY": buy,
            "CLOB SELL": sell,
            "盘口价差": (buy - sell) if buy is not None and sell is not None else None,
            "Token ID": outcome["token_id"],
        })
    quote_df = pd.DataFrame(quote_rows)
    st.dataframe(
        quote_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Gamma 概率参考": st.column_config.NumberColumn(format="%.2f%%"),
            "CLOB BUY": st.column_config.NumberColumn(format="%.4f"),
            "CLOB SELL": st.column_config.NumberColumn(format="%.4f"),
            "盘口价差": st.column_config.NumberColumn(format="%.4f"),
            "Token ID": st.column_config.TextColumn(width="large"),
        },
    )
    st.caption("CLOB BUY/SELL 为对应 outcome token 的方向性报价；无可用报价、无订单簿或请求失败时会显示为空。")
else:
    st.warning("该市场没有可识别的 outcome 数据。")

st.markdown("**本地历史快照**")
if selected["outcomes"]:
    outcome_names = [o["outcome"] for o in selected["outcomes"]]
    selected_outcome = st.selectbox("选择结果", outcome_names, key=f"history_outcome_{selected['id']}")
    hist = get_snapshot_history(selected["id"], selected_outcome)
    if not hist.empty:
        hist = hist.set_index("captured_at")
        st.line_chart(hist["price"], y_label="Gamma outcome price", x_label="快照时间")
        st.caption(f"本地已记录 {len(hist)} 个快照。只有每次点击刷新并成功获取市场数据时才会新增快照。")
    else:
        st.info("还没有该结果的本地历史快照。多次刷新后，这里会逐步形成你自己的观察曲线。")

with st.expander("数据口径与使用说明"):
    st.markdown("""
    - **市场范围**：Gamma API 返回的 `active=true`、`closed=false` 市场，按 offset 分页扫描。
    - **赔率/概率**：Gamma `outcomePrices` 是结果 token 的价格参考；价格通常在 0 到 1 之间，可近似理解为隐含概率，但不代表真实客观概率。
    - **盘口报价**：只有在选择单个市场并点击查询后，才对该市场各 outcome token 请求 CLOB `/price` 的 BUY 与 SELL。
    - **价差**：本程序按 `BUY - SELL` 展示方向性报价差；如接口不可用则留空，不会伪造价格。
    - **历史**：SQLite 保存每次手动刷新时的 Gamma outcome price 快照，不是 Polymarket 官方完整历史数据。要看官方历史，可另行调用 CLOB `/prices-history`。
    - **限制**：全市场数据量较大，API 可能限流或临时失败。可先选 500–2,500 个市场验证，再扩大扫描。
    - **安全**：本项目仅使用公开 GET 接口；没有私钥、签名、下单、撤单或钱包连接功能。
    """)

st.caption("数据来源：Polymarket Gamma API 与 CLOB API。市场数据可能延迟、变化或暂时不可用；本工具仅供信息分析。")
