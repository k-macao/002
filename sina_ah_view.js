/* 新浪财经 A+H 量价：字符图与表格。纯函数可在 Node 中离线测试。 */
(function(root,factory){
  const api=factory();
  if(typeof module==='object' && module.exports) module.exports=api;
  if(root) root.SinaAhView=api;
})(typeof window==='undefined'?globalThis:window,function(){
  'use strict';
  const PERIODS=[['week','周'],['month','月'],['quarter','季']];
  const SIDES=[['a','A'],['h','H']];
  const STATUSES=[['up','同涨'],['down','同跌'],['mixed','分歧'],['flat','持平'],['missing','单边/缺数']];
  const WIDTH=5;
  function esc(value){ return String(value??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }
  function number(value){ return typeof value==='number'&&Number.isFinite(value)?value:null; }
  function tone(value){ const n=number(value); return n===null?'missing':(n>0?'up':(n<0?'down':'flat')); }
  function pct(value,decimals=2){
    const n=number(value);
    if(n===null) return '—';
    const d=Number.isInteger(decimals)&&decimals>=0&&decimals<=6?decimals:2;
    return (n>0?'+':(n<0?'-':''))+Math.abs(n).toFixed(d)+'%';
  }
  function bar(value,width=WIDTH){
    const n=number(value);
    if(n===null) return '—';
    const w=Math.max(1,Math.min(10,Number.isInteger(width)?width:WIDTH));
    const empty='·'.repeat(w);
    if(n===0) return empty+'┼'+empty;
    const filled=Math.min(w,Math.max(1,Math.ceil(Math.abs(n))));
    return n<0?'·'.repeat(w-filled)+'▰'.repeat(filled)+'│'+empty:empty+'│'+'▰'.repeat(filled)+'·'.repeat(w-filled);
  }
  function metric(data,period){ const value=data&&typeof data==='object'?data[period]:null; return value&&typeof value==='object'?value:{}; }
  function overview(pairs){
    const out={up:0,down:0,mixed:0,flat:0,missing:0,total:0,complete:0};
    for(const pair of Array.isArray(pairs)?pairs:[]){
      if(!pair||typeof pair!=='object'||!pair.name) continue;
      out.total++;
      const a=number(metric(pair.a,'week').pct),h=number(metric(pair.h,'week').pct);
      if(a===null||h===null) out.missing++;
      else if(a===0&&h===0){out.flat++;out.complete++;}
      else if(a>0&&h>0){out.up++;out.complete++;}
      else if(a<0&&h<0){out.down++;out.complete++;}
      else{out.mixed++;out.complete++;}
    }
    return out;
  }
  function pairAi(pair,staticMode){
    if(staticMode) return {summary:'周量价待行情接口',risk:''};
    const ai=pair.ai&&typeof pair.ai==='object'?pair.ai:{};
    const llm=ai.llm&&typeof ai.llm==='object'?ai.llm:{};
    const a=number(metric(pair.a,'week').pct),h=number(metric(pair.h,'week').pct);
    let fallback='A/H 本周量价数据不足，暂不判断。',signal='数据不足';
    if(a!==null&&h!==null){
      if(a>0&&h>0){signal='A/H 同涨';fallback='A/H 同涨；观察各自量能。';}
      else if(a<0&&h<0){signal='A/H 同跌';fallback='A/H 同跌；观察各自量能。';}
      else if(a===0&&h===0){signal='A/H 持平';fallback='A/H 周涨跌持平。';}
      else{signal='A/H 方向分歧';fallback='A/H 周涨跌方向分歧；单边信号不能代表整对。';}
    }else if(a!==null||h!==null){
      signal=a!==null?'仅A侧有数据':'仅H侧有数据';
      fallback=a!==null?'A侧有周数据；H侧缺数，无法验证共振。':'H侧有周数据；A侧缺数，无法验证共振。';
    }
    let summary=String(llm.summary||ai.summary||fallback);
    signal=String(ai.signal||signal);
    if(signal&&!summary.includes(signal)) summary=signal+'；'+summary;
    return {summary,risk:String(llm.risk||ai.risk||'')};
  }
  function normalizeCode(value,side){
    const raw=String(value??'').trim();
    if(!raw) return '';
    if(side==='a'&&/^(sh|sz)\d{6}$/i.test(raw)) return raw.slice(2)+'.'+raw.slice(0,2).toUpperCase();
    if(side==='h'&&/^\d+$/.test(raw)) return raw.padStart(5,'0')+'.HK';
    if(side==='h'&&/^\d+\.HK$/i.test(raw)){const code=raw.split('.')[0];return code.padStart(5,'0')+'.HK';}
    return raw;
  }
  function code(pair,side,directory){
    const codes=pair.codes&&typeof pair.codes==='object'?pair.codes:{};
    const fallback=directory&&directory[pair.name]?directory[pair.name]:{};
    if(codes[side]) return String(codes[side]);
    if(fallback[side]) return String(fallback[side]);
    return normalizeCode(pair[side]&&pair[side].symbol,side);
  }
  function source(data){ const value=String(data&&data.source||''); return value.toLowerCase()==='sina'?'新浪财经MCP':value; }
  function metricCell(data,key,label,decimals){
    const m=metric(data,key),price=number(m.pct),volume=number(m.vol_pct);
    const title=label+'涨跌 '+pct(price,decimals)+'；日均量变 '+pct(volume,decimals);
    return `<td class="sina-ah-metric" data-period="${esc(key)}" title="${esc(title)}"><span class="sina-ah-period-label">${esc(label)} </span><b class="sina-ah-value sina-ah-${tone(price)}">${esc(pct(price,decimals))}</b><small class="sina-ah-volume sina-ah-${tone(volume)}">（量${esc(pct(volume,decimals))}）</small></td>`;
  }
  function chartCell(data,staticMode){
    const week=metric(data,'week'),price=number(week.pct),volume=number(week.vol_pct);
    const label=staticMode?'周字符图：等待行情':`周涨跌 ${pct(price)}；日均量变 ${pct(volume)}`;
    const line=(kind,value)=>`<span class="sina-ah-chart-line" data-tone="${tone(value)}"><span>${kind}</span><code class="sina-ah-chart-glyph">${esc(bar(value))}</code></span>`;
    return `<td class="sina-ah-chart" data-chart="week"><div role="img" aria-label="${esc(label)}"><span aria-hidden="true">${line('价',price)}${line('量',volume)}</span></div></td>`;
  }
  function width(value){return Array.from(String(value||'')).reduce((n,c)=>{const x=c.codePointAt(0);return n+((x>=0x1100&&x<=0x115f)||(x>=0x2e80&&x<=0xa4cf)||(x>=0xac00&&x<=0xd7a3)||(x>=0xf900&&x<=0xfaff)||(x>=0xfe10&&x<=0xfe6f)||(x>=0xff01&&x<=0xff60)||(x>=0xffe0&&x<=0xffe6)||(x>=0x1f300&&x<=0x1faff)?2:1);},0);}
  function pad(value,size){const text=String(value||'');return text+' '.repeat(Math.max(0,size-width(text)));}
  function signal(pair,staticMode){
    if(staticMode) return '待行情';
    const raw=String(pair.ai&&pair.ai.signal||pairAi(pair,false).summary);
    if(raw.includes('同涨')) return '同涨';
    if(raw.includes('同跌')) return '同跌';
    if(raw.includes('分歧')) return '分歧';
    if(raw.includes('持平')) return '持平';
    if(raw.includes('仅A')) return '仅A';
    if(raw.includes('仅H')) return '仅H';
    return '缺数';
  }
  function renderText(pairs,options={}){
    const list=Array.isArray(pairs)?pairs.filter(p=>p&&typeof p==='object'&&p.name):[];
    const d=Number.isInteger(options.decimals)?options.decimals:2;
    const entries=list.map(pair=>({pair,values:['a','h'].map(side=>{const m=metric(pair[side],'week');return pct(m.pct,d)+' / '+pct(m.vol_pct,d);})}));
    const nameWidth=Math.max(10,...entries.map(x=>width(x.pair.name)));
    const fieldWidth=Math.max(18,...entries.flatMap(x=>x.values.map(width)));
    const rows=[pad('标的',nameWidth)+'│'+pad('A 周价 / 量',fieldWidth)+'│'+pad('H 周价 / 量',fieldWidth)+'│共振',
      '─'.repeat(nameWidth)+'┼'+'─'.repeat(fieldWidth)+'┼'+'─'.repeat(fieldWidth)+'┼────────'];
    for(const {pair,values} of entries){
      rows.push(pad(pair.name,nameWidth)+'│'+pad(values[0],fieldWidth)+'│'+pad(values[1],fieldWidth)+'│'+signal(pair,options.static));
    }
    return rows.join('\n');
  }
  function renderTable(pairs,options={}){
    const list=Array.isArray(pairs)?pairs.filter(p=>p&&typeof p==='object'&&p.name):[];
    const periods=Array.isArray(options.periods)&&options.periods.length?options.periods:PERIODS;
    const sides=Array.isArray(options.sides)&&options.sides.length?options.sides:SIDES;
    const decimals=Number.isInteger(options.decimals)?options.decimals:2;
    const directory=options.directory||{};
    const headers=['标的 / 市场',...periods.map(p=>p[1]+'涨跌 / 量变'),'周字符图','来源 / 截至'];
    const head=headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('');
    const body=list.map((pair,index)=>{
      const name=String(pair.name),stripe=index%2?'even':'odd';
      const codes={a:code(pair,'a',directory),h:code(pair,'h',directory)};
      const sideRows=sides.map(([side,label])=>{
        const data=pair[side]&&typeof pair[side]==='object'?pair[side]:{};
        const src=source(data),asOf=data.as_of||'';
        return `<tr class="sina-ah-side" data-side="${esc(side)}"><th class="sina-ah-name" scope="row"><b>${esc(name)}·${esc(label)}</b>${codes[side]?`<small class="sina-ah-code">${esc(codes[side])}</small>`:''}</th>${periods.map(([key,gl])=>metricCell(data,key,gl,decimals)).join('')}${chartCell(data,options.static)}<td class="sina-ah-source"><span>${esc(src||'—')}</span>${asOf?`<small>${esc(asOf)}</small>`:''}</td></tr>`;
      }).join('');
      const ai=pairAi(pair,options.static);
      return `<tbody class="sina-ah-pair sina-ah-${stripe}" data-pair="${esc(name)}" data-code-a="${esc(codes.a)}" data-code-h="${esc(codes.h)}">${sideRows}<tr class="sina-ah-ai" data-ai="true"><td colspan="${headers.length}"><b>${esc(name)}·AI 周解读</b> <span>${esc(ai.summary)}</span>${ai.risk?` <small class="sina-ah-risk">${esc(ai.risk)}</small>`:''}</td></tr></tbody>`;
    }).join('\n');
    return `<table class="sina-ah-table" aria-label="A+H 量价字符表格"><thead><tr>${head}</tr></thead>${body||`<tbody><tr><td colspan="${headers.length}">暂无 A+H 行情</td></tr></tbody>`}</table>`;
  }
  function renderOverview(pairs,options={}){
    const counts=overview(pairs),available=options.available!==false;
    const total=Number.isInteger(options.expected)?options.expected:counts.total;
    const note=available?`${total} 对；双边周数据 ${counts.complete} 对`:`${total} 对目录；等待行情`;
    const stats=STATUSES.map(([key,label])=>`<span class="sina-ah-stat" data-status="${key}"><i>${label}</i><b>${available?counts[key]:'—'}</b></span>`).join('');
    const stack=available&&counts.total?STATUSES.filter(([key])=>counts[key]).map(([key,label])=>`<span data-status="${key}" style="width:${(counts[key]/counts.total*100).toFixed(2)}%" title="${label} ${counts[key]} 对"></span>`).join(''):'<span class="sina-ah-stack-empty">等待行情</span>';
    const accessible=available?STATUSES.map(([key,label])=>`${label} ${counts[key]} 对`).join('；'):'暂无行情，等待接口';
    return `<div class="sina-ah-overview" data-state="${available?'ready':'pending'}"><div class="sina-ah-overview-title"><b>一周 A/H 共振</b><span>${esc(note)}</span></div><div class="sina-ah-overview-stats">${stats}</div><div class="sina-ah-stack" role="img" aria-label="${esc(accessible)}">${stack}</div></div>`;
  }
  return {PERIODS,SIDES,STATUSES,esc,number,tone,pct,bar,metric,overview,pairAi,code,width,renderTable,renderOverview,renderText};
});
