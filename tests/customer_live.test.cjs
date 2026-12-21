const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../static/customer-live.js'), 'utf8');

for (const dirty of [false, true]) test(`relay refresh preserves drafts=${dirty}`, async () => {
  let refresh, replacements=0, navigations=0;
  const status={textContent:''};
  const fresh={};
  const region={dataset:{liveRegion:'backoffice-content',liveDirty:dirty?'true':''},
    isEqualNode:()=>false,contains:()=>false,querySelector:()=>null,replaceWith:()=>replacements++};
  const main={dataset:{privacyRevision:'same'},addEventListener:()=>{},
    querySelector:()=>status,querySelectorAll:()=>[region]};
  const next={querySelector:selector=>selector.startsWith('[data-live-region=')?fresh:{dataset:{privacyRevision:'same'}}};
  const responses=[
    {ok:true,status:200,redirected:true,url:'https://example.test/office-result/job',headers:new Map([['X-SalonMax-Office-Pending','/office-result/job/status']])},
    {ok:true,status:200,json:async()=>({ready:true})},
    {ok:true,status:200,redirected:false,headers:new Map([['X-SalonMax-Office-Response','1']]),text:async()=>'<html>updated</html>'}
  ];
  const requests=[];
  const context={URL,AbortController,setTimeout,clearTimeout,CustomEvent:class{},
    location:{href:'https://example.test/office/customers',origin:'https://example.test',assign:()=>navigations++,reload:()=>navigations++},
    document:{hidden:false,activeElement:{},querySelector:()=>main,importNode:x=>x,addEventListener:()=>{},dispatchEvent:()=>{}},
    DOMParser:class{parseFromString(){return next;}},addEventListener:()=>{},
    setInterval:fn=>{refresh=fn;},fetch:async url=>{requests.push(url);return responses.shift();}};
  vm.runInNewContext(source,context);
  await refresh();
  assert.equal(requests.length,3);
  assert.equal(requests[1],'/office-result/job/status');
  assert.equal(navigations,0);
  assert.equal(replacements,dirty?0:1);
  assert.equal(status.textContent,dirty?'Your unsaved details have been kept.':'');
});

for (const dirty of [false,true]) test(`open account card refreshes its QR while preserving drafts=${dirty}`,async()=>{
  let refresh,replacements=0;
  const status={textContent:''},currentDetails=[{open:true},{open:true}],freshDetails=[{open:false},{open:false}];
  const fresh={querySelectorAll:()=>freshDetails};
  const region={dataset:{liveRegion:'account-card',liveDirty:dirty?'true':''},querySelectorAll:()=>currentDetails,
    querySelector:()=>currentDetails[0],isEqualNode:()=>false,contains:()=>false,replaceWith:()=>replacements++};
  const main={dataset:{privacyRevision:'same',liveCustomer:'true'},addEventListener:()=>{},querySelector:()=>status,querySelectorAll:()=>[region]};
  const next={querySelector:selector=>selector.startsWith('[data-live-region=')?fresh:{dataset:{privacyRevision:'same'}}};
  const context={URL,AbortController,setTimeout,clearTimeout,CustomEvent:class{},
    location:{href:'https://example.test/salon/own/',origin:'https://example.test',assign:()=>{},reload:()=>{}},
    document:{hidden:false,activeElement:{},querySelector:()=>main,importNode:x=>x,addEventListener:()=>{},dispatchEvent:()=>{}},
    DOMParser:class{parseFromString(){return next;}},addEventListener:()=>{},setInterval:fn=>{refresh=fn;},
    fetch:async()=>({ok:true,status:200,redirected:false,headers:new Map(),text:async()=>'<html>new QR revision</html>'})};
  vm.runInNewContext(source,context);await refresh();
  assert.equal(replacements,dirty?0:1);
  assert.deepEqual(freshDetails,[{open:true},{open:true}]);
  assert.equal(status.textContent,dirty?'Your unsaved details have been kept.':'');
});
