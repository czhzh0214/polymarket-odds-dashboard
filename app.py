import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf

st.set_page_config(page_title="XAUUSD 黄金四周期预测", page_icon="🥇", layout="wide")
st.title("🥇 XAUUSD 黄金四周期预测")
st.caption("M15 · H1 · D1 · W1 | 公开行情 | 历史回测概率（样本不足不显示百分比）")

FRAMES = {
    "M15": ("15m", "60d", 4, "未来 1 小时"),
    "H1": ("1h", "730d", 4, "未来 4 小时"),
    "D1": ("1d", "10y", 5, "未来 5 个交易日"),
    "W1": ("1wk", "max", 4, "未来 4 周"),
}
MIN_SAMPLES = 30

@st.cache_data(ttl=90, show_spinner=False)
def load_data(interval, period):
    errors = []
    for ticker in ("XAUUSD=X", "GC=F"):
        try:
            df = yf.Ticker(ticker).history(
                period=period, interval=interval, auto_adjust=False,
                actions=False, raise_errors=True, timeout=15
            )
            if df is not None and not df.empty:
                cols = ["Open", "High", "Low", "Close"]
                if not all(c in df.columns for c in cols):
                    continue
                keep = cols + (["Volume"] if "Volume" in df.columns else [])
                df = df[keep].apply(pd.to_numeric, errors="coerce").dropna(subset=cols)
                df = df[(df.High >= df.Low) & (df.Close > 0)]
                if len(df) >= 60:
                    return df, ticker, None
            errors.append(f"{ticker}: 数据不足")
        except Exception as e:
            errors.append(f"{ticker}: {str(e)[:120]}")
    return pd.DataFrame(), None, "；".join(errors)

def indicators(df):
    x = df.copy()
    x["EMA20"] = x.Close.ewm(span=20, adjust=False).mean()
    x["EMA50"] = x.Close.ewm(span=50, adjust=False).mean()
    prev = x.Close.shift()
    tr = pd.concat([x.High-x.Low, (x.High-prev).abs(), (x.Low-prev).abs()], axis=1).max(axis=1)
    x["ATR"] = tr.rolling(14).mean()
    delta = x.Close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    x["RSI"] = 100 - 100/(1 + gain/loss.replace(0, np.nan))
    return x.dropna(subset=["EMA50", "ATR", "RSI"])

def signals(x):
    up = (x.EMA20 > x.EMA50) & (x.Close > x.EMA20)
    dn = (x.EMA20 < x.EMA50) & (x.Close < x.EMA20)
    return pd.Series(np.select([up, dn], [1, -1], default=0), index=x.index)

def backtest(x, direction, horizon):
    sig = signals(x)
    outcomes = []
    for i in range(55, len(x)-horizon):
        if int(sig.iloc[i]) != direction:
            continue
        entry, atr = float(x.Close.iloc[i]), float(x.ATR.iloc[i])
        if not np.isfinite(atr) or atr <= 0:
            continue
        target, stop = entry + direction*atr, entry - direction*atr
        for j in range(i+1, min(i+horizon+1, len(x))):
            hi, lo = float(x.High.iloc[j]), float(x.Low.iloc[j])
            hit_stop = lo <= stop if direction == 1 else hi >= stop
            hit_target = hi >= target if direction == 1 else lo <= target
            if hit_stop and hit_target:
                outcomes.append(0); break
            if hit_target:
                outcomes.append(1); break
            if hit_stop:
                outcomes.append(0); break
    n = len(outcomes)
    return n, sum(outcomes), (100*sum(outcomes)/n if n else None)

def analyze(tf):
    interval, period, horizon, horizon_label = FRAMES[tf]
    raw, ticker, err = load_data(interval, period)
    if raw.empty:
        return {"error": err or "行情数据暂不可用"}
    x = indicators(raw)
    if len(x) < 60:
        return {"error": "历史K线不足"}
    last = x.iloc[-1]
    d = int(signals(x).iloc[-1])
    close, atr = float(last.Close), float(last.ATR)
    n, wins, p = backtest(x, d, horizon) if d else (0, 0, None)
    if d == 1:
        direction, t1, t2, invalid = "看涨", close+atr, close+2*atr, close-atr
    elif d == -1:
        direction, t1, t2, invalid = "看跌", close-atr, close-2*atr, close+atr
    else:
        direction, t1, t2, invalid = "中性", None, None, None
    return dict(data=x, ticker=ticker, direction=direction, d=d, price=close, atr=atr,
                t1=t1, t2=t2, invalid=invalid, rsi=float(last.RSI), n=n, wins=wins,
                prob=p if n >= MIN_SAMPLES else None, horizon=horizon_label, time=x.index[-1])

def fmt(v):
    return "—" if v is None or not np.isfinite(v) else f"{v:,.2f}"

with st.sidebar:
    st.subheader("设置")
    if st.button("刷新行情", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    st.caption("行情缓存 90 秒")

results = {}
with st.spinner("正在读取黄金行情并计算四个周期……"):
    for tf in FRAMES:
        results[tf] = analyze(tf)

tabs = st.tabs(list(FRAMES))
for tab, tf in zip(tabs, FRAMES):
    with tab:
        r = results[tf]
        if "error" in r:
            st.error(f"{tf}：{r['error']}")
            continue
        icon = "🟢" if r["d"] == 1 else ("🔴" if r["d"] == -1 else "🟡")
        a,b,c,d = st.columns(4)
        a.metric("当前参考价", fmt(r["price"]))
        b.metric("预测方向", f"{icon} {r['direction']}")
        c.metric("ATR(14)", fmt(r["atr"]))
        d.metric("RSI(14)", f"{r['rsi']:.1f}")
        st.markdown("#### 预测价位")
        a,b,c = st.columns(3)
        a.metric("目标价 1（1 ATR）", fmt(r["t1"]))
        b.metric("目标价 2（2 ATR）", fmt(r["t2"]))
        c.metric("失效价（1 ATR）", fmt(r["invalid"]))
        st.markdown("#### 历史回测")
        a,b,c = st.columns(3)
        a.metric("有效样本", str(r["n"]))
        b.metric("目标先触达次数", str(r["wins"]))
        c.metric("历史触达率", f"{r['prob']:.1f}%" if r["prob"] is not None else "样本不足")
        st.caption(f"回测窗口：{r['horizon']}；同方向历史信号入场后，目标=1 ATR、止损=1 ATR。若同一根K线同时触及两者，保守计为止损。")
        if r["n"] < MIN_SAMPLES:
            st.warning(f"有效样本 {r['n']} 个，少于 {MIN_SAMPLES} 个，暂不显示概率。")
        st.markdown("#### 价格走势")
        st.line_chart(r["data"].tail(160)[["Close","EMA20","EMA50"]], height=280)
        st.caption(f"数据源：Yahoo Finance · {r['ticker']} · 最新K线：{r['time']}。GC=F 是 COMEX 黄金期货代理价，不等同于 XAUUSD 现货。")

st.divider()
st.subheader("四周期方向总览")
rows = []
for tf, r in results.items():
    if "error" in r:
        rows.append({"周期":tf,"方向":"数据不可用","参考价":"—","目标1":"—","失效价":"—","历史触达率":"—","样本":"—"})
    else:
        rows.append({"周期":tf,"方向":r["direction"],"参考价":fmt(r["price"]),
                     "目标1":fmt(r["t1"]),"失效价":fmt(r["invalid"]),
                     "历史触达率":f"{r['prob']:.1f}%" if r["prob"] is not None else "样本不足",
                     "样本":r["n"]})
st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
st.caption("数据说明：优先使用 Yahoo Finance XAUUSD=X；不可用时回退 GC=F。公开行情可能延迟、缺失或变更。不同经纪商的现货报价与期货报价存在价差。历史触达率仅代表这套规则在历史样本中的表现，不保证未来结果。")
