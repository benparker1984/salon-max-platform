(() => {
 let state={search:'',view:'grouped'};
 function initialise(){
  const root=document.querySelector('.day-till-log');if(!root||root.dataset.logReady)return;root.dataset.logReady='true';
  const search=root.querySelector('.day-log-search'),view=root.querySelector('.day-log-view');search.value=state.search;view.value=state.view;
  function filter(){
   state={search:search.value,view:view.value};const needle=search.value.trim().toLocaleLowerCase('en-GB');
   const grouped=root.querySelector('.day-log-grouped'),timeline=root.querySelector('.day-log-timeline');grouped.hidden=view.value!=='grouped';timeline.hidden=view.value!=='timeline';
   root.querySelectorAll('[data-log-row]').forEach(row=>{row.hidden=!!needle&&!row.textContent.toLocaleLowerCase('en-GB').includes(needle);});
   root.querySelectorAll('[data-log-group]').forEach(group=>{group.hidden=!Array.from(group.querySelectorAll('[data-log-row]')).some(row=>!row.hidden);});
   const active=view.value==='grouped'?grouped:timeline;const total=active.querySelectorAll('[data-log-row]').length,shown=Array.from(active.querySelectorAll('[data-log-row]')).filter(row=>!row.hidden).length;
   root.querySelector('.day-log-search-status').textContent=needle?`${shown} matching transactions out of ${total}. Day totals above remain unfiltered.`:'';
  }
  search.addEventListener('input',filter);view.addEventListener('change',filter);filter();
 }
 initialise();document.addEventListener('salonmax:region-updated',event=>{if(event.detail?.region==='backoffice-content')initialise();});
})();
