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
  const RISK_BOILERPLATE=new Set(['等待双边日K；缺数不视作零。','两市场方向不一致，单边信号不能代表整对。','量能缺失时不能确认资金配合。','若后续缩量或回落，需重新评估。','若后续继续放量下跌，需留意承压延续。','仅描述周量价，不代表下一周方向。']);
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
  function sideData(pair,side){ const value=pair&&typeof pair==='object'?pair[side]:null; return value&&typeof value==='object'?value:{}; }
  function sideAvailable(data,periods=PERIODS){ return periods.some(([key])=>{const m=metric(data,key);return number(m.pct)!==null||number(m.vol_pct)!==null;}); }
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
  function sideSignal(data){
    const m=metric(data,'week'),p=number(m.pct),v=number(m.vol_pct);
    if(p===null) return '周数据不足';
    if(v===null) return p===0?'价格持平，量能暂缺':'涨跌有数据，量能暂缺';
    if(p>0) return v>0?'量价齐升':v<0?'缩量上涨':'上涨，量能持平';
    if(p<0) return v>0?'放量下跌':v<0?'缩量下跌':'下跌，量能持平';
    return v>0?'价格持平，放量':v<0?'价格持平，缩量':'价量持平';
  }
  function cleanMissing(summary){ return String(summary||'').replace(/^仅[AH]侧有数据[；;：: ]*/,'').replace(/[；;，,]?[AH]侧缺数(?:，无法验证共振)?[。.]?/g,'').replace(/[；;，,]?无法验证共振[。.]?/g,'').replace(/^[；;，,。. ]+|[；;，,。. ]+$/g,''); }
  function pairAi(pair,staticMode){
    if(staticMode) return {summary:'',risk:''};
    const ai=pair.ai&&typeof pair.ai==='object'?pair.ai:{};
    const llm=ai.llm&&typeof ai.llm==='object'?ai.llm:{};
    const a=number(metric(pair.a,'week').pct),h=number(metric(pair.h,'week').pct);
    let fallback='A/H 周数据不足',signal='数据不足';
    if(a!==null&&h!==null){
      if(a>0&&h>0){signal='A/H 同涨';fallback='A/H 同涨；观察各自量能。';}
      else if(a<0&&h<0){signal='A/H 同跌';fallback='A/H 同跌；观察各自量能。';}
      else if(a===0&&h===0){signal='A/H 持平';fallback='A/H 周涨跌持平。';}
      else{signal='A/H 方向分歧';fallback='A/H 周涨跌方向分歧；单边信号不能代表整对。';}
    }else if(a!==null||h!==null){
      const side=a!==null?'A':'H';signal='仅'+side+'侧有数据';fallback=side+'侧'+sideSignal(sideData(pair,side.toLowerCase()));
    }
    let summary=String(llm.summary||ai.summary||fallback);
    signal=String(ai.signal||signal);
    if(a===null&&h===null) summary=['a','h'].some(side=>number(metric(sideData(pair,side),'week').vol_pct)!==null)?'A/H 周价缺数':'A/H 周数据不足';
    else if(a===null||h===null){
      if(!llm.summary&&(!ai.summary||ai.summary===fallback||ai.summary.includes('侧缺数'))) summary=fallback;
      else summary=cleanMissing(summary)||fallback;
    }else{summary=summary.replace(/^A\/H\s*/,'');signal=signal.replace(/^A\/H\s*/,'');if(signal&&!summary.includes(signal)) summary=signal+'；'+summary;}
    let risk=String(llm.risk||'').trim();
    if(RISK_BOILERPLATE.has(risk)||risk===summary) risk='';
    return {summary,risk};
  }
  function groupSummary(ai){
    if(!ai||typeof ai!=='object') return '';
    const top=Array.isArray(ai.top)?ai.top.filter(Boolean).map(String):[];
    if(top.length) return '异动：'+top.join('、');
    const summary=String(ai.summary||''),match=summary.match(/量价异动优先观察：([^。]+)/);
    if(match) return '异动：'+match[1];
    return summary&&!['至少一侧','同涨','同跌','方向分歧'].some(x=>summary.includes(x))?summary:'';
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
  function metadata(pairs,sides=SIDES){
    const sources=[],dates=[],bySide={};
    for(const [side] of sides){
      bySide[side]={sources:[],dates:[]};
      for(const pair of Array.isArray(pairs)?pairs:[]){const data=sideData(pair,side),src=source(data),date=String(data.as_of||'');if(src){sources.push(src);if(!bySide[side].sources.includes(src)) bySide[side].sources.push(src);}if(date){dates.push(date);if(!bySide[side].dates.includes(date)) bySide[side].dates.push(date);}}
    }
    const unique=values=>Array.from(new Set(values));
    const common=values=>{const counts=new Map();for(const value of values) counts.set(value,(counts.get(value)||0)+1);let best='',n=0;for(const [value,count] of counts) if(count>n){best=value;n=count;}return best;};
    const sourceCommon=common(sources),dateCommon=common(dates);
    const sideCommon=field=>Object.fromEntries(sides.map(([side])=>[side,common((Array.isArray(pairs)?pairs:[]).map(pair=>{const data=sideData(pair,side);return field==='sources'?source(data):String(data.as_of||'');}).filter(Boolean))]));
    const sourceSideCommon=sideCommon('sources'),dateSideCommon=sideCommon('dates');
    const exceptions=(field,expected)=>sides.some(([side])=>bySide[side][field].length>1&&bySide[side][field].some(value=>value!==(expected[side]||'')));
    return {sources:unique(sources),dates:unique(dates),source:unique(sources).length===1?sources[0]:'',date:unique(dates).length===1?dates[0]:'',source_common:sourceCommon,date_common:dateCommon,
      source_by_side:Object.fromEntries(Object.entries(bySide).map(([side,v])=>[side,v.sources])),date_by_side:Object.fromEntries(Object.entries(bySide).map(([side,v])=>[side,v.dates])),source_side_common:sourceSideCommon,date_side_common:dateSideCommon,source_exceptions:exceptions('sources',sourceSideCommon),date_exceptions:exceptions('dates',dateSideCommon)};
  }
  function metaText(meta,field,sides=SIDES){
    const values=meta[field+'s']||[];if(values.length===1) return values[0];if(values.length<2) return '';
    const grouped=meta[field+'_side_common']||{};
    if(new Set(Object.values(grouped).filter(Boolean)).size>1) return sides.filter(([side])=>grouped[side]).map(([side,label])=>label+' '+grouped[side]).join(' / ');
    return String(meta[field+'_common']||values[0]);
  }
  function rowMeta(meta,data,side){
    const src=source(data),date=String(data.as_of||'');
    const expectedSource=(meta.source_side_common||{})[side]||meta.source_common,expectedDate=(meta.date_side_common||{})[side]||meta.date_common;
    return {source:src&&src!==expectedSource?src:'',date:date&&date!==expectedDate?date:''};
  }
  function metricCell(data,key,label,decimals){
    const m=metric(data,key),price=number(m.pct),volume=number(m.vol_pct);
    if(price===null&&volume===null) return key==='week'?`<td class="sina-ah-metric" data-period="${esc(key)}"><span class="sina-ah-missing">${esc(label)}缺数</span></td>`:`<td class="sina-ah-metric" data-period="${esc(key)}" aria-hidden="true"></td>`;
    const title=[price===null?'':label+'涨跌 '+pct(price,decimals),volume===null?'':label+'日均量变 '+pct(volume,decimals)].filter(Boolean).join('；');
    const volumeHtml=volume===null?'':`<small class="sina-ah-volume sina-ah-${tone(volume)}">量 ${esc(pct(volume,decimals))}</small>`;
    const priceHtml=price===null?'':`<b class="sina-ah-value sina-ah-${tone(price)}">${esc(pct(price,decimals))}</b>`;
    return `<td class="sina-ah-metric" data-period="${esc(key)}" title="${esc(title)}"><span class="sina-ah-period-label">${esc(label)} </span>${priceHtml}${volumeHtml}</td>`;
  }
  function chartCell(data,staticMode){
    const week=metric(data,'week'),price=number(week.pct),volume=number(week.vol_pct);
    const label=staticMode?'周字符图：等待行情':[price===null?'':`周涨跌 ${pct(price)}`,volume===null?'':`日均量变 ${pct(volume)}`].filter(Boolean).join('；');
    const line=(kind,value)=>number(value)===null?'':`<span class="sina-ah-chart-line" data-tone="${tone(value)}"><span>${kind}</span><code class="sina-ah-chart-glyph">${esc(bar(value))}</code></span>`;
    return `<td class="sina-ah-chart" data-chart="week"><div role="img" aria-label="${esc(label)}"><span aria-hidden="true">${line('价',price)}${line('量',volume)}</span></div></td>`;
  }
  function width(value){return Array.from(String(value||'')).reduce((n,c)=>{const x=c.codePointAt(0);return n+((x>=0x1100&&x<=0x115f)||(x>=0x2e80&&x<=0xa4cf)||(x>=0xac00&&x<=0xd7a3)||(x>=0xf900&&x<=0xfaff)||(x>=0xfe10&&x<=0xfe6f)||(x>=0xff01&&x<=0xff60)||(x>=0xffe0&&x<=0xffe6)||(x>=0x1f300&&x<=0x1faff)?2:1);},0);}
  function pad(value,size){const text=String(value||'');return text+' '.repeat(Math.max(0,size-width(text)));}
  function signal(pair,staticMode){
    if(staticMode) return '待行情';
    const a=number(metric(pair.a,'week').pct),h=number(metric(pair.h,'week').pct);
    if(a!==null&&h===null) return '仅A';
    if(h!==null&&a===null) return '仅H';
    const raw=String(pair.ai&&pair.ai.signal||pairAi(pair,false).summary);
    if(raw.includes('同涨')) return '同涨';
    if(raw.includes('同跌')) return '同跌';
    if(raw.includes('分歧')) return '分歧';
    if(raw.includes('持平')) return '持平';
    return '缺数';
  }
  function textValue(data,decimals,compact){const m=metric(data,'week'),p=number(m.pct),v=number(m.vol_pct);const value=x=>{const text=pct(x,decimals);return compact?text.replace(/%$/,''):text;};if(p===null&&v===null) return '—';if(p===null) return '量'+value(v);if(v===null) return value(p);return value(p)+(compact?'/':' / ')+value(v);}
  function renderText(pairs,options={}){
    const list=Array.isArray(pairs)?pairs.filter(p=>p&&typeof p==='object'&&p.name):[];
    const d=Number.isInteger(options.decimals)?options.decimals:2;
    const entries=list.map(pair=>({pair,values:['a','h'].map(side=>textValue(sideData(pair,side),d,options.compact))}));
    const nameWidth=Math.max(10,...entries.map(x=>width(x.pair.name)));
    const fieldWidth=Math.max(options.compact?14:16,...entries.flatMap(x=>x.values.map(width)));
    const unit=options.compact?'%':'';
    const rows=[pad('标的',nameWidth)+'│'+pad('A 价/量'+unit,fieldWidth)+'│'+pad('H 价/量'+unit,fieldWidth)+'│共振',
      '─'.repeat(nameWidth)+'┼'+'─'.repeat(fieldWidth)+'┼'+'─'.repeat(fieldWidth)+'┼──────'];
    for(const {pair,values} of entries) rows.push(pad(pair.name,nameWidth)+'│'+pad(values[0],fieldWidth)+'│'+pad(values[1],fieldWidth)+'│'+signal(pair,options.static));
    return rows.join('\n');
  }
  function renderTable(pairs,options={}){
    const list=Array.isArray(pairs)?pairs.filter(p=>p&&typeof p==='object'&&p.name):[];
    const requested=Array.isArray(options.periods)&&options.periods.length?options.periods:PERIODS;
    const sides=Array.isArray(options.sides)&&options.sides.length?options.sides:SIDES;
    const periods=options.static?requested:requested.filter(([key])=>key==='week'||list.some(pair=>sides.some(([side])=>{const m=metric(sideData(pair,side),key);return number(m.pct)!==null||number(m.vol_pct)!==null;})));
    const decimals=Number.isInteger(options.decimals)?options.decimals:2;
    const directory=options.directory||{},meta=metadata(list,sides);
    const showSource=!options.static&&meta.source_exceptions,showDate=!options.static&&meta.date_exceptions;
    const sourceMode=showSource||showDate?'rows':'hidden';
    const headers=['标的 / 市场',...periods.map(p=>p[1]+'涨跌 / 量变'),'周字符图',...(sourceMode==='rows'?['来源 / 截至']:[])];
    const head=headers.map(h=>`<th scope="col">${esc(h)}</th>`).join('');
    if(!options.static&&list.length&&!list.some(pair=>sides.some(([side])=>sideAvailable(sideData(pair,side),periods)))){
      return `<table class="sina-ah-table" data-source-mode="${sourceMode}" aria-label="A+H 量价字符表格"><tbody><tr class="sina-ah-side" data-empty-pair="true"><th class="sina-ah-name" scope="row"><b>A/H</b></th><td class="sina-ah-empty" colspan="${headers.length-1}">暂无行情</td></tr></tbody></table>`;
    }
    const body=list.map((pair,index)=>{
      const name=String(pair.name),stripe=index%2?'even':'odd';
      const codes={a:code(pair,'a',directory),h:code(pair,'h',directory)};
      const pairAvailable=sides.some(([side])=>sideAvailable(sideData(pair,side),periods));
      if(!options.static&&!pairAvailable){
        return `<tbody class="sina-ah-pair sina-ah-${stripe}" data-pair="${esc(name)}" data-code-a="${esc(codes.a)}" data-code-h="${esc(codes.h)}"><tr class="sina-ah-side" data-empty-pair="true"><th class="sina-ah-name" scope="row"><b>${esc(name)}</b></th><td class="sina-ah-empty" colspan="${periods.length+1+(sourceMode==='rows'?1:0)}" data-empty="true">A/H 暂无行情</td></tr></tbody>`;
      }
      const sideRows=sides.map(([side,label],position)=>{
        const data=sideData(pair,side),exceptions=rowMeta(meta,data,side),available=sideAvailable(data,periods);
        const visibleName=position===0?name+'·'+label:label;
        const nameCell=`<th class="sina-ah-name" scope="row" aria-label="${esc(name)}·${esc(label)}"><b>${esc(visibleName)}</b>${codes[side]&&(options.static||available)?`<small class="sina-ah-code">${esc(codes[side])}</small>`:''}</th>`;
        if(!available){
          const empty=options.static?'':'暂无行情';
          return `<tr class="sina-ah-side" data-side="${esc(side)}" data-empty="true">${nameCell}<td class="sina-ah-empty" colspan="${periods.length+1+(sourceMode==='rows'?1:0)}" data-empty="true">${empty}</td></tr>`;
        }
        const sourceCell=sourceMode==='rows'?`<td class="sina-ah-source">${showSource&&exceptions.source?`<span>${esc(exceptions.source)}</span>`:''}${showDate&&exceptions.date?`<small>${esc(exceptions.date)}</small>`:''}</td>`:'';
        return `<tr class="sina-ah-side" data-side="${esc(side)}">${nameCell}${periods.map(([key,gl])=>metricCell(data,key,gl,decimals)).join('')}${chartCell(data,options.static)}${sourceCell}</tr>`;
      }).join('');
      if(options.static) return `<tbody class="sina-ah-pair sina-ah-${stripe}" data-pair="${esc(name)}" data-code-a="${esc(codes.a)}" data-code-h="${esc(codes.h)}">${sideRows}</tbody>`;
      const ai=pairAi(pair,false);
      return `<tbody class="sina-ah-pair sina-ah-${stripe}" data-pair="${esc(name)}" data-code-a="${esc(codes.a)}" data-code-h="${esc(codes.h)}">${sideRows}<tr class="sina-ah-ai" data-ai="true"><td colspan="${headers.length}"><b aria-label="${esc(name)} AI 周解读">AI</b> <span>${esc(ai.summary)}</span>${ai.risk?` <small class="sina-ah-risk">${esc(ai.risk)}</small>`:''}</td></tr></tbody>`;
    }).join('\n');
    return `<table class="sina-ah-table" data-source-mode="${sourceMode}" aria-label="A+H 量价字符表格"><thead><tr>${head}</tr></thead>${body||`<tbody><tr><td colspan="${headers.length}">暂无 A+H 行情</td></tr></tbody>`}</table>`;
  }
  function renderOverview(pairs,options={}){
    const counts=overview(pairs),available=options.available!==false;
    const total=Number.isInteger(options.expected)?options.expected:counts.total;
    const note=available?'':`${total} 对目录；等待行情`;
    if(!available) return `<div class="sina-ah-overview" data-state="pending"><div class="sina-ah-overview-title"><b>一周 A/H 共振</b><span>${esc(note)}</span></div></div>`;
    const stats=STATUSES.filter(([key])=>counts[key]).map(([key,label])=>`<span class="sina-ah-stat" data-status="${key}"><i>${label}</i><b>${counts[key]}</b></span>`).join('');
    const stack=counts.total?STATUSES.filter(([key])=>counts[key]).map(([key,label])=>`<span data-status="${key}" style="width:${(counts[key]/counts.total*100).toFixed(2)}%" title="${label} ${counts[key]} 对"></span>`).join(''):'<span class="sina-ah-stack-empty">等待行情</span>';
    const accessible=STATUSES.map(([key,label])=>`${label} ${counts[key]} 对`).join('；');
    return `<div class="sina-ah-overview" data-state="ready"><div class="sina-ah-overview-title"><b>一周 A/H 共振</b></div><div class="sina-ah-overview-stats">${stats}</div><div class="sina-ah-stack" role="img" aria-label="${esc(accessible)}">${stack}</div></div>`;
  }
  return {PERIODS,SIDES,STATUSES,esc,number,tone,pct,bar,metric,sideData,sideAvailable,overview,pairAi,groupSummary,code,width,metadata,metaText,rowMeta,renderTable,renderOverview,renderText};
});
