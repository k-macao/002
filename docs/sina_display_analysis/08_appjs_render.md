# 08 `app.js` renderAh/renderMcp 逐段：helpers、静态骨架回退、pill/summary

页面侧渲染在 `app.js` 第 1347 行起的 IIFE 中（`新浪财经（新浪 MCP 总
报告）` 注释块）。它与 `sources.py` 是**同一配置的两套同构消费方**：
输入多一个 `display_config`（来自 `/api/sina`），无 level 参数（页面恒
全量）。本页逐段给出行为与原文。

## 一、IIFE 结构与元素引用

```javascript
(function(){
  const ahBox=document.getElementById('sinaAhList');
  const mcpBox=document.getElementById('sinaMcpList');
  const ahSummary=document.getElementById('sinaAhSummary');
  const mcpSummary=document.getElementById('sinaMcpSummary');
  const pillEl=document.getElementById('sinaPill');
  if(!ahBox && !mcpBox) return;          // 骨架不存在（非本页）直接退出
  …
  async function load(){ … }
  load();
})();
```

| 元素 id | 位置 | 内容 |
|---|---|---|
| `sinaAhCard`（容器，index.html） | 金十快讯后、热力图前 | AH 卡外壳（tag/sub 骨架 + `sinaAhList`） |
| `sinaAhList` | 卡内 | `<li class="radar-item">` 行列表 |
| `sinaAhSummary` | 卡内说明区 | 动态 summary（见第四节） |
| `sinaMcpCard` / `sinaMcpList` / `sinaMcpSummary` | AH 卡后 | 市场透视卡同构 |
| `sinaPill` | 页面胶囊 | `A+H 量价 + 市场透视 {n} 组 · 拉取 {pulled_at}` |

静态托管（GitHub Pages）下 `load()` 直接 return——骨架里的占位文案
（index.html 内联）保持原样，这是「回退」的第二层含义（数据层回退 +
展示层骨架）。

## 二、helper 函数（PR #98 新增的配置读取层）

```javascript
function esc(s){ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;')
  .replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }

function pctText(v,dec){ const d=(typeof dec==='number')?dec:2;
  return (typeof v==='number'&&isFinite(v))?(v>0?'+':'')+v.toFixed(d)+'%':'—'; }

function dispOf(rep){ return (rep&&rep.display_config&&
  typeof rep.display_config==='object')?rep.display_config:{}; }
function labelOf(d,key,def){ return (d[key]&&d[key].label)||def; }
function tplOf(d,key,name,def){ return (d[key]&&d[key].templates&&
  d[key].templates[name])||def; }
function decOf(d,key,metric,def){ const m=d[key]&&d[key].metrics&&
  d[key].metrics[metric]; return (m&&typeof m.decimals==='number')?m.decimals:(def||2); }
function fmt(tpl,vars){ return String(tpl).replace(/\{(\w+)\}/g,
  (m,k)=>(Object.prototype.hasOwnProperty.call(vars,k)?vars[k]:m)); }
```

要点：

- `pctText(v,dec)`：`dec` 非数字 → 2（与配置回退同值）；非数值 → `—`
  （与 sources `_bit` 的占位一致）；`v>0` 才加 `+`（零不加）。
- `dispOf`：`display_config` 缺失/非对象 → `{}`——**回退总开关**。
- `fmt`：`{key}` 替换；未知占位原样保留（`hasOwnProperty` 守卫，
  防 `__proto__` 等原型键注入）。
- 回退默认值与 `labelOf/tplOf/decOf` 的调用点默认值 = 注册表值
  （逐字节一致原则，见第 04 页 3.3 表）。

## 三、`renderAh(rep)` 逐段

```javascript
function renderAh(rep){
  if(!ahBox||!rep||!rep.ah_vp||!rep.ah_vp.pairs) return;   // guards
  const ah=rep.ah_vp;
  if(ahSummary){ ahSummary.innerHTML=
    `A+H 量价 <mark class="num">${ah.n_pairs||ah.pairs.length}</mark> 对`
    +`（周 / 月 / 季，拉取 ${esc(rep.pulled_at||'—')}，前复权日K聚合）：`
    +`涨跌幅=周期末收盘环比；量变=日均成交量环比；缺数「—」不补零。`; }

  const d=dispOf(rep);
  const grans=(d.periods&&d.periods.length)
    ? d.periods.map(p=>[p.key,p.label])
    : [['week','周'],['month','月'],['quarter','季']];
  const sides=(d.sides&&d.sides.length)
    ? d.sides.map(x=>[x.key,x.label])
    : [['a','A'],['h','H']];
  const dec=decOf(d,'ah_vp','pct',2);
  let html='';
  for(const pair of ah.pairs){
    const name=esc(pair.name||'');
    for(const [sk,sl] of sides){
      const data=pair[sk];
      if(!data) continue;                       // 单侧失败省略
      const bits=grans.map(([g,gl])=>{
        const m=data[g];
        if(!m||typeof m.pct!=='number') return gl+' —';
        let t=`${gl} ${pctText(m.pct,dec)}`;
        if(typeof m.vol_pct==='number') t+=`（量${pctText(m.vol_pct,dec)}）`;
        return t;
      });
      html+=`<li class="radar-item"><b>${name}·${sl}</b> ${bits.join(' · ')}</li>`;
    }
  }
  if(html) ahBox.innerHTML=html;
}
```

与 sources 的差异（逐条）：

| 点 | sources（推送） | app.js（页面） |
|---|---|---|
| 容器 | `<div class="ev">` | `<li class="radar-item">` |
| 周期档位 | 按 `level` 过滤 | **恒全量**（periods 全取，等价 L2） |
| 周期顺序 | level 降序（周→月→季） | `d.periods` 声明序（week→month→quarter，同为周→月→季） |
| 精度 | `pct_dec`（display_config） | `decOf(d,'ah_vp','pct',2)` 同源 |
| summary | 无（卡副标题在 hdr） | 有 `ahSummary` 动态说明 |
| 转义 | `_esc` | `esc` 同四实体 |

**页面没有档位收敛**——这是设计决定：页面是参考位（PR #88 口径
「页面 `#indicatorLibSection` 保持参考位」的同哲学），推送才按档收敛。

## 四、`renderMcp(mcp)` 逐段

### 4.1 guards 与 summary

```javascript
function renderMcp(mcp){
  if(!mcpBox||!mcp||!mcp.ok) return;
  if(mcpSummary){ mcpSummary.innerHTML=
    `市场透视 <mark class="num">${mcp.n||0}</mark> 组`
    +`（新浪 MCP 七工具，拉取 ${esc(mcp.pulled_at||'—')}）：涨跌分布 / 热搜热度 / 重大事项 / 信披考评 / 美股资金；单组失败整组省略。`; }
  const d=dispOf(mcp);
  let html='';
```

### 4.2 两市涨跌（模板驱动）

```javascript
const cb=mcp.cn_breadth;
if(cb){
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'cn_breadth','A股涨跌'))}</b> `
    +fmt(tplOf(d,'cn_breadth','row','上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）'),
         {up:cb.up,flat:cb.flat,down:cb.down,total:cb.total,date:esc(cb.date||'')})
    +fmt(tplOf(d,'cn_breadth','extreme',' · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家'),
         {up_extreme:cb.up_extreme,down_extreme:cb.down_extreme})+`</li>`;
}
```

- 页面**恒带 extreme 段**（等价 L2）；推送按 level 开关——同一模板，
  不同拼接策略；
- `date` 过 `esc()` 后入 vars（sources 是 `.format` 直插，因 date 来自
  载荷且已按字符串处理——两端对 date 的转义时机不同但输出等价，
  date 格式 `YYYY-MM-DD` 无实体字符）。

美股行同构（`us_breadth` row+extreme 模板与回退值同 sources）。

### 4.3 热榜两行

```javascript
if(mcp.cn_hot&&mcp.cn_hot.length){
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'cn_hot','A股热搜·热度'))}</b> `
    +mcp.cn_hot.map(r=>`${esc(r.name)}${typeof r.pv==='number'?' '+r.pv:''}`).join(' · ')
    +`</li>`;
}
if(mcp.hk_hot&&mcp.hk_hot.length){
  const hkDec=decOf(d,'hk_hot','percent',2);
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'hk_hot','港股热度'))}</b> `
    +mcp.hk_hot.map(r=>{
      let t='';
      if(typeof r.pct==='number'){const a=r.pct>0?'↑':(r.pct<0?'↓':'·');
        t=` ${a} ${pctText(r.pct,hkDec)}`;}
      return esc(r.name)+t;
    }).join(' · ')+`</li>`;
}
```

- pv 用 `typeof === 'number'`（JSON 解析后 int 即 number）；
- 港股箭头三态与 `pctText` 精度同 sources。

### 4.4 事项/考评/资金三行（level 恒满）

```javascript
if(mcp.events&&mcp.events.items&&mcp.events.items.length){
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'events','重大事项'))}</b> ${esc(mcp.events.date||'')}：`
    +mcp.events.items.map(i=>esc(i.name)+(i.title?' '+esc(i.title):'')).join(' · ')+`</li>`;
}
if(mcp.rating&&mcp.rating.years&&mcp.rating.years.length){
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'rating','信披考评'))}</b> ${esc(mcp.rating.symbol||'')} `
    +mcp.rating.years.map(y=>`${esc(y.year)} ${esc(y.level)}${esc(y.descrip)}`).join(' · ')+`</li>`;
}
if(mcp.us_flow){
  const f=mcp.us_flow;
  const bits=[`成交额${money(f.amount,false)}`,`净流入${money(f.net,true)}`];
  if(typeof f.transcnt==='number') bits.push((f.transcnt/1e4).toFixed(1)+'万笔');
  html+=`<li class="radar-item"><b>${esc(labelOf(d,'us_flow','美股资金'))}</b> ${esc(f.symbol||'')} `
    +bits.join(' · ')+`（${esc(f.date||'')}）</li>`;
}
if(html) mcpBox.innerHTML=html;
```

`money(v,signed)`（IIFE 顶部）与 sources `_money` 同构三分支。

### 4.5 与 sources 的行为对照总表

| 行 | 档位 | 标签来源 | 模板 | 精度 | 转义 |
|---|---|---|---|---|---|
| A股涨跌 | 页面恒带 extreme | `labelOf` 回退字面量 | `fmt(tplOf…)` | 计数直插 | date esc |
| 美股涨跌 | 同上 | 同上 | 同上 | 直插 | time esc |
| A股热搜 | 恒渲染 | 同上 | 列表拼装 | pv 直插 | name esc |
| 港股热度 | 恒渲染 | 同上 | 列表拼装 | `decOf(hk_hot)` | name esc |
| 重大事项 | 恒渲染 | 同上 | 列表拼装 | — | name/title/date esc |
| 信披考评 | 恒渲染 | 同上 | 列表拼装 | — | 全字段 esc |
| 美股资金 | 恒渲染 | 同上 | 列表拼装 | money/万笔固定 | symbol/date esc |
| AH 各行 | 恒全周期 | （行首无 label，`名·侧`） | `_bit`/`pctText` | `decOf(ah_vp)` | name esc |

## 五、`load()` 与失败语义

```javascript
async function load(){
  if(typeof isGithubPages!=='undefined' && isGithubPages) return;  // 静态托管
  try{
    const res=await fetch('api/sina');
    if(!res.ok) return;                       // HTTP 非 200：保留骨架
    const data=await res.json();
    if(!data||!data.ok) return;               // ok=false：骨架原样（不渲染空卡）
    if(pillEl){ pillEl.textContent=
      `A+H 量价 + 市场透视 ${data.n||0} 组 · 拉取 ${data.pulled_at||'—'}`; }
    renderAh(data);
    renderMcp(data);
  }catch(e){ /* 静态托管 / 离线：保留骨架 */ }
}
```

三层容错：① 静态托管不请求；② HTTP 失败/`ok=false` → 骨架（index.html
内联的说明文案可见，不出现空卡）；③ 网络异常 → 静默保留骨架。
`renderAh/renderMcp` 内部再按组守卫（组缺 → 该行不渲染）。

## 六、页面文案与 hallmark 关系

页面侧新增/改动的中文文案会进 `hallmark_deai.py` 体检（`report index.html
--css styles.css --surface page`，基线 **65 分**过线）：

- 本轮重构**未改** index.html 与 styles.css → 分数不变（65→65）；
- AH summary 的中文长句（「涨跌幅=周期末收盘环比；…」）是既有文案，
  重构中原样保留；
- 若未来改 summary/tag 文案：注意标点预算（中点 `·` 计数）与破折号
  密度闸门（F23）——PR #97 的教训：pill 中点串联曾使标点 9→10、
  分数 64<65，改括号式后过线。

## 七、测试锚点

`app.js` 无独立 JS 测试（仓库无 JS 测试运行器）——行为由以下夹持：

1. `test_sources.SinaAhCardTest/SinaMcpCardTest`：同配置下 sources 的
   输出（两端共享配置与回退值，逻辑同构人工审查）；
2. `test_hallmark_deai`：index.html 文案闸门（65 分线）；
3. `node --check app.js`：语法门禁（门禁脚本内执行）；
4. 静态骨架：index.html 内联占位文案由 hallmark 与人工审阅覆盖。
