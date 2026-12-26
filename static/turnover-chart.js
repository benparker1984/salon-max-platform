(() => {
 let remembered=null;
 function initialise(){
 const root=document.querySelector('.turnover-report');if(!root||root.dataset.chartReady)return;root.dataset.chartReady='true';
 const data=JSON.parse(document.getElementById('turnover-report-data').textContent);
 const $=s=>root.querySelector(s),dayms=86400000;
 const index=s=>Math.floor(Date.parse(s+'T00:00:00Z')/dayms);
 const iso=n=>new Date(n*dayms).toISOString().slice(0,10);
 const fmt=n=>new Date(n*dayms).toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
 const today=index(data.today),earliest=Math.min(today,...data.rows.map(r=>index(r.day))),minimum=Math.min(earliest,today-59);
 const params=new URLSearchParams(location.search),valid=s=>/^\d{4}-\d{2}-\d{2}$/.test(s||'')&&Number.isFinite(index(s));
 let start=remembered?.start ?? (valid(params.get('graph_from'))?index(params.get('graph_from')):today-59);
 let end=remembered?.end ?? (valid(params.get('graph_to'))?index(params.get('graph_to')):today);
 start=Math.max(minimum,Math.min(start,today));end=Math.max(start,Math.min(end,today));
 let selected=remembered?.selected ?? (valid(params.get('selected_day'))?index(params.get('selected_day')):end);
 let focusYear=remembered?.focusYear ?? new Date(end*dayms).getUTCFullYear(),focusMonth=remembered?.focusMonth ?? new Date(end*dayms).getUTCMonth(),daily=[];
 const metric=$('.report-metric'),site=$('.report-site'),chart=$('.report-chart'),overview=$('.report-overview');
 const preferredMetric=remembered?.metric ?? params.get('graph_metric'),preferredSite=remembered?.site ?? params.get('graph_site');
 if([...metric.options].some(o=>o.value===preferredMetric))metric.value=preferredMetric;
 if([...site.options].some(o=>o.value===preferredSite))site.value=preferredSite;
 const pounds=v=>new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(v/100);
 const number=v=>metric.value==='transactions'?Math.round(v).toLocaleString('en-GB'):new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(v/100);
 function url(day){const u=new URL(location.href);u.searchParams.set('selected_day',iso(day));u.searchParams.set('graph_from',iso(start));u.searchParams.set('graph_to',iso(end));u.searchParams.set('graph_metric',metric.value);u.searchParams.set('graph_site',site.value);u.hash='day-till-log';return u;}
 function aggregate(){const map=new Map();for(const r of data.rows){if(site.value&&r.site!==site.value)continue;const n=index(r.day);if(n>today)continue;const row=map.get(n)||{value:0,count:0};row.value+=r[metric.value];row.count+=r.transactions;map.set(n,row);}daily=[];for(let n=minimum;n<=today;n++)daily.push({day:n,...(map.get(n)||{value:0,count:0})});}
 function button(text,active,action){const b=document.createElement('button');b.type='button';b.textContent=text;b.setAttribute('aria-pressed',String(active));b.onclick=action;return b;}
 function calendar(){
  const years=$('.report-years'),months=$('.report-months'),days=$('.report-days');years.replaceChildren();months.replaceChildren();days.replaceChildren();
  for(let year=new Date(minimum*dayms).getUTCFullYear();year<=new Date(today*dayms).getUTCFullYear();year++)years.append(button(year,year===focusYear,()=>{focusYear=year;setRange(Math.floor(Date.UTC(year,0,1)/dayms),Math.floor(Date.UTC(year,11,31)/dayms));}));
  for(let month=0;month<12;month++){const name=new Date(Date.UTC(2000,month,1)).toLocaleDateString('en-GB',{month:'short',timeZone:'UTC'});const b=button(name,month===focusMonth,()=>{focusMonth=month;setRange(Math.floor(Date.UTC(focusYear,month,1)/dayms),Math.floor(Date.UTC(focusYear,month+1,0)/dayms));});b.disabled=Date.UTC(focusYear,month,1)>today*dayms||Date.UTC(focusYear,month+1,0)<minimum*dayms;months.append(b);}
  const count=new Date(Date.UTC(focusYear,focusMonth+1,0)).getUTCDate();
  for(let day=1;day<=count;day++){const n=Math.floor(Date.UTC(focusYear,focusMonth,day)/dayms);if(n>today)break;const a=document.createElement('a');a.href=url(n);a.textContent=day;const small=document.createElement('small');small.textContent=new Date(n*dayms).toLocaleDateString('en-GB',{weekday:'short',timeZone:'UTC'});a.append(small);a.setAttribute('aria-label','Open transactions for '+fmt(n));if(n===selected)a.setAttribute('aria-current','date');days.append(a);}
 }
 function path(rows,x,y){return rows.map((r,i)=>(i?'L':'M')+x(r.day).toFixed(2)+','+y(r.value).toFixed(2)).join(' ');}
 function daySummary(n){
  if(!$('.report-day-summary'))return;
  const r=(data.daily||[]).find(r=>r.day===iso(n)&&r.site===(site.value||'*'))||{sales:0,cash:0,card:0,customers:0,transactions:0,walkins:0,course_visits:0,course_customers:0};
  $('.report-day-title').textContent=fmt(n)+' · at a glance';$('.report-day-revenue').textContent=pounds(r.sales);
  const pieces=[{name:'Cash',value:r.cash,color:'#0f766e'},{name:'Card',value:r.card,color:'#4f46e5'},{name:'Other methods',value:r.sales-r.cash-r.card,color:'#ef730b'}];
  const total=pieces.reduce((sum,p)=>sum+Math.max(0,p.value),0);let cursor=0;
  const stops=pieces.map(p=>{const begin=cursor;cursor+=total?Math.max(0,p.value)/total*100:0;return `${p.color} ${begin}% ${cursor}%`;});
  $('.report-donut').style.background=total?'conic-gradient('+stops.join(',')+')':'#dce6ec';
  $('.report-donut').setAttribute('aria-label',fmt(n)+': revenue '+pounds(r.sales)+', cash '+pounds(r.cash)+', card '+pounds(r.card));
  $('.report-payment-legend').innerHTML=pieces.map(p=>`<span><i style="background:${p.color}"></i>${p.name}: <b>${pounds(p.value)}</b></span>`).join('');
  $('.report-day-cards').innerHTML=`<div><strong>${r.customers}</strong><span>Customers served</span></div><div><strong>${r.transactions}</strong><span>Completed transactions</span></div><div><strong>${r.course_visits}</strong><span>Used existing course · visits</span></div><div><strong>${r.course_customers}</strong><span>Customers using course minutes</span></div>`;
  $('.report-day-caption').textContent='Identified customers are counted once for this day and selected site. '+r.walkins+' transactions have no linked customer account. Existing-course visits use recorded course-minute payments, not simply a zero price.'+(pieces.some(p=>p.value<0)?' Net revenue includes negative amounts; the doughnut shows positive portions only.':'');
 }
 function point(n){n=Math.max(start,Math.min(end,n));selected=n;if(remembered)remembered.selected=n;const row=daily[n-minimum]||{value:0,count:0};const text=fmt(n)+' · '+number(row.value)+' · '+row.count+' transactions';$('.report-point').textContent=text;$('.report-open-day').href=url(n);$('.report-open-day').textContent='Open '+fmt(n)+' transactions ↓';$('.report-tooltip').textContent=text;daySummary(n);}
 function draw(){
  aggregate();const rows=daily.filter(r=>r.day>=start&&r.day<=end),total=rows.reduce((s,r)=>s+r.value,0),count=rows.reduce((s,r)=>s+r.count,0),high=Math.max(metric.value==='transactions'?1:100,...rows.map(r=>r.value)),low=Math.min(0,...rows.map(r=>r.value)),span=high-low||1;
  const width=Math.max(360,Math.round(chart.getBoundingClientRect().width));chart.setAttribute('viewBox',`0 0 ${width} 310`);
  const x=n=>75+(n-start)/Math.max(1,end-start)*(width-95),y=v=>260-(v-low)/span*235;
  let svg='';for(let i=0;i<=4;i++){const v=low+span*i/4;svg+=`<line class="grid" x1="75" x2="${width-20}" y1="${y(v)}" y2="${y(v)}"/><text x="69" y="${y(v)+4}" text-anchor="end">${number(v)}</text>`;}
  svg+=`<path class="report-line" d="${path(rows,x,y)}"/>`;
  if(rows.length<=100)svg+=rows.map(r=>`<circle class="report-dot" cx="${x(r.day)}" cy="${y(r.value)}" r="3"/>`).join('');
  const ticks=width<600?2:5;for(let i=0;i<=ticks;i++){const n=Math.round(start+(end-start)*i/ticks);if(i&&n===start)continue;svg+=`<text x="${x(n)}" y="291" text-anchor="${i===0?'start':i===ticks?'end':'middle'}">${fmt(n)}</text>`;}
  chart.innerHTML=svg;chart.setAttribute('aria-label',metric.selectedOptions[0].text+' from '+fmt(start)+' to '+fmt(end)+': '+number(total));
  $('.report-summary').innerHTML=`<span>${fmt(start)} – ${fmt(end)}<strong>${number(total)}</strong></span><span>Daily average<strong>${number(total/rows.length)}</strong></span><span>Transactions<strong>${count.toLocaleString('en-GB')}</strong></span>`;
  $('.report-empty').hidden=count>0;$('.report-from').value=iso(start);$('.report-to').value=iso(end);
  const ox=n=>(n-minimum)/Math.max(1,today-minimum)*1100;
  const overviewHigh=Math.max(1,...daily.map(r=>r.value)),overviewLow=Math.min(0,...daily.map(r=>r.value));
  const overviewY=v=>55-(v-overviewLow)/(overviewHigh-overviewLow)*48;
  overview.innerHTML=`<path d="M0,60 ${path(daily,ox,overviewY).replace(/^M/,'L')} L1100,60Z" fill="#9aaeb8"/><rect x="${ox(start)}" y="1" width="${Math.max(3,ox(end)-ox(start))}" height="62" fill="#155e75" fill-opacity=".17" stroke="#155e75" stroke-width="2"/>`;
  for(const [selector,value] of [['.report-start-slider',start],['.report-end-slider',end]]){const slider=$(selector);slider.max=String(today-minimum);slider.value=String(value-minimum);slider.setAttribute('aria-valuetext',fmt(value));}
  $('.report-daily-table tbody').innerHTML=rows.slice(-4000).map(r=>`<tr><td><a href="${url(r.day).pathname+url(r.day).search}">${fmt(r.day)}</a></td><td>${number(r.value)}</td><td>${r.count}</td></tr>`).join('');
  remembered={start,end,selected,focusYear,focusMonth,metric:metric.value,site:site.value};calendar();point(selected);
 }
 function setRange(a,b,focus=true){start=Math.max(minimum,Math.min(a,today));end=Math.max(start,Math.min(b,today));if(focus){const date=new Date(end*dayms);focusYear=date.getUTCFullYear();focusMonth=date.getUTCMonth();}selected=Math.max(start,Math.min(selected,end));$('.report-validation').hidden=true;draw();}
 function shift(direction){const size=end-start+1;let a=start+direction*size,b=end+direction*size;if(a<minimum){b+=minimum-a;a=minimum;}if(b>today){a-=b-today;b=today;}setRange(a,b);}
 $('.report-prev').onclick=()=>shift(-1);$('.report-next').onclick=()=>shift(1);
 root.querySelectorAll('[data-preset]').forEach(b=>b.onclick=()=>{const n=b.dataset.preset;setRange(n==='all'?minimum:n==='today'?today:today-(n==='week'?6:29),today);});
 [metric,site].forEach(el=>el.onchange=draw);
 for(const selector of ['.report-from','.report-to'])$(selector).onchange=()=>{const a=$('.report-from').value,b=$('.report-to').value;if(!valid(a)||!valid(b)||a>b){$('.report-validation').hidden=false;return;}setRange(index(a),index(b));};
 $('.report-start-slider').oninput=e=>setRange(minimum+Number(e.target.value),end);
 $('.report-end-slider').oninput=e=>setRange(start,minimum+Number(e.target.value));
 chart.onpointermove=e=>{const box=chart.getBoundingClientRect();const width=Math.max(360,Math.round(box.width)),x=(e.clientX-box.left)/box.width*width;point(Math.round(start+(x-75)/(width-95)*(end-start)));$('.report-tooltip').hidden=false;};
 chart.onpointerleave=()=>{$('.report-tooltip').hidden=true;};
 chart.onclick=()=>{location.href=url(selected);};
 let drag=null;overview.onpointerdown=e=>{overview.setPointerCapture(e.pointerId);drag={x:e.clientX,start,end};};
 overview.onpointermove=e=>{if(!drag)return;const shift=Math.round((e.clientX-drag.x)/overview.getBoundingClientRect().width*(today-minimum));const width=drag.end-drag.start;let a=Math.max(minimum,Math.min(today-width,drag.start+shift));setRange(a,a+width);};
 overview.onpointerup=()=>{drag=null;};overview.onpointercancel=()=>{drag=null;};
 draw();
 }
 initialise();
 document.addEventListener('salonmax:region-updated',event=>{if(event.detail?.region==='backoffice-content')initialise();});
})();
