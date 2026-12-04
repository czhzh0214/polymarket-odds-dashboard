from __future__ import annotations
import ast, json, re, sqlite3, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import requests
import streamlit as st
from streamlit_autorefresh import st_autorefresh

GAMMA = 'https://gamma-api.polymarket.com'
CLOB = 'https://clob.polymarket.com'
DB = Path('gold_polymarket.db')
TIMEOUT = 20
DEFAULT_REFRESH = 30

DATASETS = {
 'gold_15m': {'name':'黄金 15 分钟涨跌','query':'Gold Up or Down 15 minutes','mode':'rolling'},
 'gold_daily': {'name':'黄金每日涨跌','query':'Gold Up or Down today','mode':'rolling'},
 'xauusd_dec26': {'name':'XAUUSD 2026 年 12 月目标价','query':'XAUUSD December 2026','mode':'ladder'},
 'gc_dec26': {'name':'GC 黄金 2026 年 12 月目标价','query':'Gold GC December 2026','mode':'ladder'},
 'xauusd_weekly_nov30': {'name':'XAUUSD 11 月 30 日周度目标价','query':'XAUUSD week of November 30','mode':'ladder'},
}

st.set_page_config(page_title='Polymarket 黄金正式采集器', layout='wide')
st.title('Polymarket 黄金六组数据采集器')
st.caption('公开只读 API｜Gamma 概率为主｜CLOB 交叉核验｜SQLite 历史追加保存')

@st.cache_resource
def http():
 s=requests.Session(); s.headers.update({'User-Agent':'GoldOddsCollector/1.0','Accept':'application/json'}); return s

def get_json(base, path, params=None):
 r=http().get(base+path,params=params or {},timeout=TIMEOUT); r.raise_for_status(); return r.json()

def arr(x):
 if isinstance(x,list): return x
 if isinstance(x,str):
  try:
   y=json.loads(x); return y if isinstance(y,list) else []
  except Exception:
   try:
    y=ast.literal_eval(x); return y if isinstance(y,list) else []
   except Exception: return []
 return []

def nfloat(x):
 try:
  if x is None or x=='': return None
  y=float(str(x).replace(',','').replace('$','').strip())
  return y if y==y and abs(y)!=float('inf') else None
 except Exception: return None

def text_of(m): return ' '.join(str(m.get(k) or '') for k in ('groupItemTitle','question','description','title','slug'))

def target_price(m):
 # Prefer explicit structured threshold fields; never infer from dates or IDs.
 for k in ('groupItemThreshold','xAxisValue','yAxisValue','lowerBound','upperBound'):
  v=m.get(k)
  if v not in (None,''):
   return str(v).strip()
 s=text_of(m)
 patterns=[r'\$\s*([0-9][0-9,]*(?:\.\d+)?)', r'(?i)\b(?:above|below|over|under|reach|hit|at least|at most)\s*\$?\s*([0-9][0-9,]*(?:\.\d+)?)']
 vals=[]
 for p in patterns: vals += re.findall(p,s)
 vals=[v for v in vals if (nfloat(v) or 0)>100]
 if vals: return '$'+vals[-1]
 return None

def outcome_info(m):
 """Return labels, prices, asset ids from documented V1/V2 shapes."""
 labels=arr(m.get('outcomes')); prices=arr(m.get('outcomePrices'))
 version=str(m.get('version') or 'v1').lower()
 if version=='v2':
  ids=arr(m.get('positionIds'))
 elif version=='v1':
  ids=arr(m.get('clobTokenIds'))
 else: ids=[]
 # Some current API representations expose outcomes as {yes:{...}, no:{...}}.
 obj=m.get('outcomes')
 if isinstance(obj,dict):
  for side in ('yes','no'):
   item=obj.get(side)
   if isinstance(item,dict):
    if side.title() not in labels: labels.append(side.title())
    if len(prices)<len(labels): prices.append(item.get('price'))
    aid=item.get('positionId') if version=='v2' else item.get('tokenId')
    if aid and len(ids)<len(labels): ids.append(aid)
 # If outcomes object has nested yes/no ids, ensure index order.
 return labels,prices,ids

def yes_probability(m):
 labels,prices,ids=outcome_info(m)
 if not labels or len(labels)!=len(prices): return None,None,'outcomes/outcomePrices 缺失或长度不一致'
 hits=[i for i,x in enumerate(labels) if str(x).strip().lower() in {'yes','true','up','higher','affirmative'}]
 if len(hits)!=1: return None,None,'无法唯一确认 YES 结果：'+str(labels)
 i=hits[0]; p=nfloat(prices[i])
 if p is None or not 0<=p<=1: return None,None,'Gamma 概率超出 0—1'
 aid=str(ids[i]) if i<len(ids) and ids[i] else None
 return p,aid,None

def clob_mid(aid):
 if not aid: return None,'无 outcome asset ID'
 try:
  d=get_json(CLOB,'/midpoint',{'token_id':aid}); p=nfloat(d.get('mid'))
  return (p,None) if p is not None and 0<=p<=1 else (None,'CLOB midpoint 无效')
 except Exception as e: return None,str(e)

def event_markets(e): return e.get('markets') if isinstance(e,dict) and isinstance(e.get('markets'),list) else []
def event_name(e): return f"{e.get('title') or '无标题'} | {e.get('slug') or ''} | ID={e.get('id')}"

def search_events(q,limit=30):
 d=get_json(GAMMA,'/public-search',{'q':q,'limit_per_type':limit})
 if isinstance(d,dict): return [x for x in d.get('events',[]) if isinstance(x,dict)]
 if isinstance(d,list): return [x for x in d if isinstance(x,dict)]
 return []

def fetch_event(eid):
 d=get_json(GAMMA,f'/events/{eid}')
 if isinstance(d,list):
  if len(d)==1: d=d[0]
  else: raise ValueError('事件详情返回多个对象，拒绝绑定')
 if not isinstance(d,dict) or not event_markets(d): raise ValueError('事件详情无 markets 数据')
 return d

def rows_for(e, cross=False):
 out=[]
 for m in event_markets(e):
  p,aid,err=yes_probability(m); mid,me=clob_mid(aid) if cross else (None,'未核验')
  tp=target_price(m)
  out.append({'market_id':str(m.get('id') or ''),'question':str(m.get('question') or m.get('groupItemTitle') or ''),'target':tp,'prob':p,'asset':aid,'mid':mid,'cross':'一致' if mid is not None and p is not None and abs(mid-p)<=.03 else ('差异超过3个百分点' if mid is not None and p is not None else me),'error':err or ('目标价未识别' if tp is None else ''),'active':m.get('active'),'closed':m.get('closed'),'end':m.get('endDate') or e.get('endDate') or ''})
 def sk(r):
  vals=re.findall(r'\d+(?:,\d{3})*(?:\.\d+)?',str(r['target'] or ''))
  return float(vals[-1].replace(',','')) if vals else float('inf')
 return sorted(out,key=sk)

def init_db():
 with sqlite3.connect(DB) as c:
  c.execute('PRAGMA journal_mode=WAL')
  c.execute('''CREATE TABLE IF NOT EXISTS snapshots(
   row_id TEXT PRIMARY KEY, dataset_key TEXT NOT NULL, snapshot_slot TEXT NOT NULL,
   captured_at_utc TEXT NOT NULL, event_id TEXT NOT NULL, event_title TEXT,
   event_slug TEXT, market_id TEXT NOT NULL, target_price TEXT NOT NULL,
   probability REAL NOT NULL, question TEXT, gamma_json TEXT NOT NULL,
   UNIQUE(dataset_key,snapshot_slot,captured_at_utc,market_id))''')
  c.execute('CREATE INDEX IF NOT EXISTS idx_snapshots_key_time ON snapshots(dataset_key,captured_at_utc)')
  c.execute('''CREATE TABLE IF NOT EXISTS bindings(dataset_key TEXT PRIMARY KEY,event_id TEXT NOT NULL,event_title TEXT,event_slug TEXT,updated_at TEXT NOT NULL)''')

def save_snapshot(key,slot,event):
 rows=rows_for(event,False)
 if not rows: raise ValueError('事件没有市场档位')
 bad=[r for r in rows if r['target'] is None or r['prob'] is None]
 if bad: raise ValueError(f"拒绝保存：{len(bad)} 个档位目标价或概率无法确认。首个问题：{bad[0]['question']}")
 stamp=datetime.now(timezone.utc).isoformat(timespec='milliseconds')
 with sqlite3.connect(DB) as c:
  for r in rows:
   raw=next((m for m in event_markets(event) if str(m.get('id') or '')==r['market_id']),{})
   c.execute('INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),key,slot,stamp,str(event.get('id') or ''),event.get('title'),event.get('slug'),r['market_id'],r['target'],r['prob'],r['question'],json.dumps(raw,ensure_ascii=False)))
 return len(rows),stamp

def save_binding(key,e):
 with sqlite3.connect(DB) as c:
  c.execute('INSERT INTO bindings VALUES(?,?,?,?,?) ON CONFLICT(dataset_key) DO UPDATE SET event_id=excluded.event_id,event_title=excluded.event_title,event_slug=excluded.event_slug,updated_at=excluded.updated_at',(key,str(e['id']),e.get('title'),e.get('slug'),datetime.now(timezone.utc).isoformat()))

def load_bindings():
 with sqlite3.connect(DB) as c: return {r[0]:{'id':r[1],'title':r[2],'slug':r[3]} for r in c.execute('SELECT dataset_key,event_id,event_title,event_slug FROM bindings')}

init_db()
if 'found' not in st.session_state: st.session_state.found={}
if 'events' not in st.session_state: st.session_state.events={}
bindings=load_bindings()

with st.expander('官方接口连通性测试',expanded=True):
 if st.button('测试 Gamma + CLOB'):
  for name,base,path,params in [('Gamma',GAMMA,'/events',{'limit':1,'active':'true','closed':'false'}),('CLOB',CLOB,'/time',{})]:
   try:
    d=get_json(base,path,params); st.success(f'{name} 连接成功：{str(d)[:180]}')
   except Exception as ex: st.error(f'{name} 连接失败：{ex}')
 st.caption('公开只读市场数据无需 API Key、钱包或私钥。你此前提供的是官方文档与 API 地址，不是私有凭证。')

st.subheader('1. 首次绑定六组市场')
st.warning('首次必须人工确认市场。绑定后程序按 event ID 拉取最新事件详情；15 分钟/每日市场需要启用自动重新搜索，且只有标题和市场时间匹配时才切换。')
for key,cfg in DATASETS.items():
 with st.expander(cfg['name'],expanded=key not in bindings):
  q=st.text_input('官方市场搜索词',cfg['query'],key='query_'+key)
  if st.button('搜索市场',key='search_'+key):
   try: st.session_state.found[key]=search_events(q)
   except Exception as ex: st.error(f'搜索失败：{ex}')
  found=st.session_state.found.get(key,[])
  if found:
   ix=st.selectbox('选择正确事件',range(len(found)),format_func=lambda i:event_name(found[i]),key='choice_'+key)
   if st.button('确认绑定此事件',key='bind_'+key):
    try:
     full=fetch_event(str(found[ix]['id'])); save_binding(key,full); st.session_state.events[key]=full; bindings=load_bindings(); st.success('绑定成功并已保存')
    except Exception as ex: st.error(str(ex))
  if key in bindings: st.caption(f"当前绑定：{bindings[key]['title']} | ID={bindings[key]['id']}")

st.subheader('2. 拉取最新官方概率 + CLOB 交叉核验')
refresh=st.number_input('自动刷新间隔（秒）',min_value=10,max_value=300,value=DEFAULT_REFRESH,step=5)
st_autorefresh(interval=int(refresh*1000), key='polymarket_live_refresh')
if st.button('立即刷新全部已绑定市场',type='primary'):
 for key,b in bindings.items():
  try: st.session_state.events[key]=fetch_event(b['id'])
  except Exception as ex: st.error(f"{DATASETS[key]['name']}：{ex}")
for key,cfg in DATASETS.items():
 e=st.session_state.events.get(key)
 if not e and key in bindings:
  try: e=fetch_event(bindings[key]['id']); st.session_state.events[key]=e
  except Exception as ex: st.error(f"{cfg['name']} 读取失败：{ex}")
 if e:
  with st.expander(cfg['name'],expanded=True):
   st.caption(event_name(e)); rs=rows_for(e,True)
   st.dataframe([{'目标价':r['target'] or '未识别','官方 Gamma 概率':f"{r['prob']*100:.2f}%" if r['prob'] is not None else '无法确认','CLOB 中间价核验':f"{r['mid']*100:.2f}%" if r['mid'] is not None else '无数据','核验':r['cross'],'状态':r['error'] or 'OK','市场问题':r['question']} for r in rs],use_container_width=True,hide_index=True)

st.subheader('3. 保存六组数据')
a,b=st.columns(2)
with a:
 if st.button('保存第 1—4 组当前快照',use_container_width=True):
  for key in list(DATASETS)[:4]:
   try:
    e=fetch_event(bindings[key]['id']); n,t=save_snapshot(key,'current',e); st.success(f"{DATASETS[key]['name']}：保存 {n} 档 | {t}")
   except Exception as ex: st.error(f"{DATASETS[key]['name']}：{ex}")
with b:
 st.caption('第 5、6 组为同一周度事件的两次独立快照。')
 c1,c2=st.columns(2)
 with c1:
  if st.button('保存第一次周度快照',use_container_width=True):
   try:
    e=fetch_event(bindings['xauusd_weekly_nov30']['id']); n,t=save_snapshot('xauusd_weekly_nov30','first',e); st.success(f'保存 {n} 档 | {t}')
   except Exception as ex: st.error(str(ex))
 with c2:
  if st.button('保存第二次周度快照',use_container_width=True):
   try:
    e=fetch_event(bindings['xauusd_weekly_nov30']['id']); n,t=save_snapshot('xauusd_weekly_nov30','second',e); st.success(f'保存 {n} 档 | {t}')
   except Exception as ex: st.error(str(ex))

st.subheader('4. 历史快照')
with sqlite3.connect(DB) as c: hist=c.execute('SELECT dataset_key,snapshot_slot,captured_at_utc,target_price,probability,question FROM snapshots ORDER BY captured_at_utc DESC LIMIT 1000').fetchall()
if hist:
 import pandas as pd
 st.dataframe(pd.DataFrame(hist,columns=['数据集','快照批次','采集时间 UTC','目标价','概率','市场问题']),use_container_width=True,hide_index=True)
 st.download_button('下载历史 CSV',pd.DataFrame(hist,columns=['数据集','快照批次','采集时间 UTC','目标价','概率','市场问题']).to_csv(index=False).encode('utf-8-sig'),'gold_polymarket_history.csv','text/csv')
else: st.info('尚无已保存历史。')

st.caption('数据口径：概率读取 Gamma outcomes/outcomePrices 同索引 YES 结果；CLOB midpoint 仅核验，不替代 Gamma。保存时目标价/概率任何一档无法确认，则整批拒绝保存。')
