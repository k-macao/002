/* node --test test_sina_ah_view.js */
const test=require('node:test');
const assert=require('node:assert/strict');
const view=require('./sina_ah_view.js');
const pair=(name='工商银行',a=1.2,h=-0.8)=>({name,a:{week:{pct:a,vol_pct:-5.3}},h:{week:{pct:h,vol_pct:2.1}}});

test('signed characters, zero and missing remain distinct',()=>{
  assert.equal(view.bar(null),'—');
  assert.equal(view.bar(NaN),'—');
  assert.equal(view.bar(0),'·····┼·····');
  assert.equal(view.bar(.2),'·····│▰····');
  assert.equal(view.bar(-2.1),'··▰▰▰│·····');
  assert.equal(view.bar(99),'·····│▰▰▰▰▰');
  assert.equal(view.pct(0),'0.00%');
  assert.equal(view.pct(-0),'0.00%');
  assert.equal(view.pct(1.2),'+1.20%');
});

test('compact character table keeps units in the header',()=>{
  const text=view.renderText([pair()],{compact:true});
  assert.match(text,/A 价\/量%/);
  assert.match(text,/\+1\.20\/-5\.30/);
  assert.doesNotMatch(text,/\+1\.20%/);
  const aligned=text.split('\n').filter(x=>x.includes('│')).map(x=>x.split('│'));
  for(const field of [0,1,2]) assert.equal(new Set(aligned.map(x=>view.width(x[field]))).size,1);
});

test('overview hides zero categories and AI avoids repeated A/H context',()=>{
  const row=pair('工商银行',1,2);
  const html=view.renderOverview([row],{available:true});
  assert.doesNotMatch(html,/data-status="flat"/);
  assert.doesNotMatch(html,/双边周数据/);
  assert.match(view.pairAi(row,false).summary,/^同涨/);
  assert.doesNotMatch(view.pairAi(row,false).summary,/A\/H/);
});

test('overview counts use both sides and missing is not zero',()=>{
  const rows=[pair('同涨',1,2),pair('同跌',-1,-2),pair('分歧',1,-2),pair('持平',0,0),pair('单边',1,null),pair('缺数',null,null)];
  assert.deepEqual(view.overview(rows),{up:1,down:1,mixed:1,flat:1,missing:2,total:6,complete:4});
  assert.equal(view.tone(null),'missing');
  assert.equal(view.tone(0),'flat');
});

test('copyable character table keeps all rows and missing values',()=>{
  const rows=[pair('工商银行',1.2,-0.8),pair('中国银行',null,null)];
  rows[1].a.week.vol_pct=rows[1].h.week.vol_pct=null;
  const text=view.renderText(rows);
  assert.match(text,/│A 价\/量/);
  assert.match(text,/工商银行/);
  assert.match(text,/\+1\.20% \/ -5\.30%/);
  assert.doesNotMatch(text,/— \/ —/);
  assert.match(text,/│—/);
  assert.match(text,/分歧/);
  assert.match(text,/缺数/);
  assert.match(view.renderText(rows,{static:true}),/待行情/);
  rows[0].ai={};
  assert.match(view.renderText(rows),/分歧/);
  rows[0].a.week.pct=100;rows[0].a.week.vol_pct=-100;
  const aligned=view.renderText(rows).split('\n').filter(x=>x.includes('│')).map(x=>x.split('│'));
  for(const field of [0,1,2]) assert.equal(new Set(aligned.map(x=>view.width(x[field]))).size,1);
});

test('table has grouped rows, explicit chart and escaped names',()=>{
  const rows=[pair('<测试>'),pair('中国银行',-1,-2)];
  const html=view.renderTable(rows,{directory:{'<测试>':{a:'601398.SH',h:'01398.HK'}}});
  assert.equal((html.match(/<tbody /g)||[]).length,2);
  assert.equal((html.match(/data-side=/g)||[]).length,4);
  assert.equal((html.match(/data-ai=/g)||[]).length,2);
  assert.equal((html.match(/data-chart=/g)||[]).length,4);
  assert.match(html,/&lt;测试&gt;·A/);
  assert.doesNotMatch(html,/<测试>/);
  assert.match(html,/601398\.SH/);
  assert.match(html,/sina-ah-odd/);
  assert.match(html,/sina-ah-even/);
  assert.match(html,/aria-label="周涨跌 \+1\.20%；日均量变 -5\.30%"/);
});

test('static mode labels missing data without inventing quotes',()=>{
  const html=view.renderTable([{name:'工商银行'}],{static:true});
  assert.doesNotMatch(html,/周量价待行情接口/);
  assert.doesNotMatch(html,/data-ai=/);
  assert.match(html,/data-empty="true"/);
  assert.doesNotMatch(html,/data-period=/);
  assert.match(view.renderOverview([pair()],{available:false,expected:30}),/等待行情/);
  assert.match(view.renderOverview([pair()],{available:false,expected:30}),/data-state="pending"/);
  assert.match(view.renderOverview([pair()],{available:true}),/data-state="ready"/);
});

test('table omits source/date even when row metadata differs',()=>{
  const rows=[pair('工商银行'),pair('中国银行')];
  for(const row of rows){row.a.source='新浪财经MCP';row.a.as_of='2026-12-11';row.h.source='AlphaPilot';row.h.as_of='2026-12-11';}
  rows[1].a.source='AlphaPilot';rows[1].a.as_of='2026-12-10';
  const html=view.renderTable(rows);
  assert.equal((html.match(/<th scope="col">/g)||[]).length,3);
  assert.doesNotMatch(html,/来源|截至|AlphaPilot|新浪财经MCP|2026-12-1[01]|data-source-mode|sina-ah-source/);
  assert.equal((html.match(/<b>工商银行·A<\/b>/g)||[]).length,1);
  assert.doesNotMatch(html,/<b>工商银行·H<\/b>/);
  assert.match(html,/aria-label="工商银行·H"/);
  assert.equal((html.match(/<b aria-label="[^"]* AI 周解读">AI<\/b>/g)||[]).length,2);
});

test('empty pairs and periods are compact without inventing quotes',()=>{
  const rows=[pair('工商银行'),{name:'中国银行'}];
  rows[0].h=null;
  const html=view.renderTable(rows);
  assert.match(html,/data-empty-pair="true"/);
  assert.match(html,/A\/H 暂无行情/);
  assert.match(html,/暂无行情/);
  assert.equal((html.match(/data-ai=/g)||[]).length,1);
  assert.doesNotMatch(html,/data-period="month"/);
  assert.doesNotMatch(html,/>—<\/b>/);
  rows[0].a.week.pct=null;rows[0].a.month={pct:1};
  assert.match(view.renderTable(rows),/data-period="month"/);
  assert.match(view.renderTable(rows),/量 -5\.30%/);
  rows[0].a.week.vol_pct=null;
  assert.match(view.renderTable(rows),/周缺数/);
  const empty=view.renderTable([{name:'工商银行'},{name:'中国银行'}]);
  assert.equal((empty.match(/暂无行情/g)||[]).length,1);
  assert.doesNotMatch(empty,/data-ai=/);
});

test('beginner translation uses plain language and keeps missing distinct',()=>{
  assert.equal(view.beginner({pct:2,vol_pct:3}).label,'放量上涨');
  assert.equal(view.beginner({pct:2,vol_pct:-3}).label,'缩量上涨');
  assert.equal(view.beginner({pct:-2,vol_pct:3}).label,'放量下跌');
  assert.equal(view.beginner({pct:-2,vol_pct:-3}).label,'缩量下跌');
  assert.equal(view.beginner({pct:2}).label,'量能待确认');
  assert.equal(view.beginner({}).label,'周数据不足');
  assert.match(view.beginner({pct:2,vol_pct:3}).plain,/量能配合/);
  assert.doesNotMatch(view.beginner({pct:2,vol_pct:3}).plain,/必涨|建议买入/);
});

test('beginner pair text, example and table labels are visible',()=>{
  const rows=[pair('工商银行',1.2,-0.8)];
  rows[0].a.week.volume_ratio=1.6;
  rows[0].a.week.turnover_pct=60;
  rows[0].h.week.volume_ratio=.9;
  assert.match(view.beginnerPairText(rows[0]),/A 缩量上涨（量比 1\.60）/);
  assert.match(view.beginnerPairText(rows[0]),/H 放量下跌（量比 0\.90）/);
  assert.match(view.beginnerExample(rows),/例如 工商银行·A/);
  assert.match(view.beginnerExample(rows),/缩量上涨/);
  assert.match(view.beginnerGuide(rows),/不等于资金净流入/);
  const html=view.renderTable(rows);
  assert.match(html,/sina-ah-plain-label/);
  assert.match(html,/缩量上涨/);
  assert.match(html,/data-sina-ah-beginner="true"/);
  assert.match(html,/A 缩量上涨（量比 1\.60）/);
});
