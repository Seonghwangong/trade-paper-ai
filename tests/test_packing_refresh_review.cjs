const {test}=require('node:test');const assert=require('node:assert/strict');
const {bind}=require('../app/static/packing-refresh-review.js');
function input(value){return {value,message:'',listeners:{},get valueAsNumber(){return Number(this.value)},get validity(){return {valid:this.value!==''&&Number.isFinite(Number(this.value))&&Number(this.value)>0&&!this.message}},setCustomValidity(message){this.message=message},addEventListener(event,fn){this.listeners[event]=fn}}}
function setup(netValue,grossValue,language='en'){
 const net=input(netValue),gross=input(grossValue),listeners={};
 const row={querySelector:selector=>selector.includes('net_weight')?net:gross};
 const form={querySelectorAll:()=>[row],addEventListener:(event,fn)=>listeners[event]=fn,reportValidity:()=>net.validity.valid&&gross.validity.valid};
 bind(form,language);return {net,gross,form,listeners};
}
test('gross below net is invalid without altering either value; correcting gross clears the error',()=>{
 const {net,gross}=setup('3','2');assert.match(gross.message,/at least net/);assert.equal(net.value,'3');assert.equal(gross.value,'2');
 gross.value='3';gross.listeners.input();assert.equal(gross.message,'');assert.equal(gross.validity.valid,true);
 net.value='4';net.listeners.change();assert.match(gross.message,/at least net/);
});
test('Korean correction is attached to gross field and submit blocks invalid state',()=>{
 const {gross,listeners}=setup('3','2','ko');let prevented=false;
 listeners.submit({preventDefault(){prevented=true}});assert.equal(prevented,true);assert.match(gross.message,/총중량은 순중량 이상/);
});
test('blank or individually invalid weights keep native validation; equal micro weights are valid',()=>{
 for(const values of [['','2'],['2',''],['NaN','2']]){const {gross}=setup(...values);assert.equal(gross.message,'')}
 const {gross,listeners}=setup('0.000001','0.000001');assert.equal(gross.message,'');
 listeners.submit({preventDefault(){assert.fail('valid values must submit')}});
});

function enhanced(language='en') {
 const net=input('3'),gross=input('6'), listeners={}, button={disabled:false};
 let notice=null;
 const form={dataset:{packingReview:'true'}, action:'https://example.invalid/packing-sync/PK-FAKE',
  querySelectorAll:()=>[{querySelector:s=>s.includes('net_weight')?net:gross}],
  querySelector:s=>s.startsWith('button')?button:notice,
  append:n=>notice=n, addEventListener:(e,fn)=>listeners[e]=fn, reportValidity:()=>true};
 const node=()=>({dataset:{},textContent:'',setAttribute(){},children:[],querySelector(){return this.children[0]},append(n){this.children.push(n)}});
 global.document={createElement:node}; global.FormData=class{};
 const navigated=[];global.window={location:{assign:url=>navigated.push(url)}};
 bind(form,language);
 return {form,button,net,gross,navigated,notice:()=>notice,submit:()=>listeners.submit({preventDefault(){}})};
}
test('stale comparison keeps entered values, offers explicit latest review and prevents retry',async()=>{
 const ui=enhanced();let calls=0;global.fetch=async()=>{calls++;return {status:409,ok:false}};
 await ui.submit();assert.equal(ui.net.value,'3');assert.equal(ui.gross.value,'6');
 assert.equal(ui.button.disabled,true);assert.match(ui.notice().textContent,/document changed/);
 assert.equal(ui.notice().children[0].href,ui.form.action);
 await ui.submit();assert.equal(calls,1);assert.deepEqual(ui.navigated,[]);
});
test('Korean validation rejection permits correction and successful application navigates once',async()=>{
 const ui=enhanced('ko');global.fetch=async()=>({status:422,ok:false});
 await ui.submit();assert.equal(ui.button.disabled,false);assert.match(ui.notice().textContent,/입력 내용은 유지/);
 global.fetch=async()=>({status:200,ok:true,redirected:true,url:'https://example.invalid/edit-packing/PK-FAKE'});
 await ui.submit();assert.deepEqual(ui.navigated,['https://example.invalid/edit-packing/PK-FAKE']);
});
test('network and server uncertainty keep values, link saved document and prevent duplicate apply',async()=>{
 for(const fail of [async()=>{throw Error('offline')},async()=>({status:500,ok:false})]){
  const ui=enhanced();let calls=0;global.fetch=async()=>{calls++;return fail()};
  await ui.submit();await ui.submit();assert.equal(calls,1);assert.equal(ui.button.disabled,true);
  assert.equal(ui.net.value,'3');assert.equal(ui.notice().children[0].href,'https://example.invalid/edit-packing/PK-FAKE');
 }
});
test('double submit during an outstanding apply sends only one request',async()=>{
 const ui=enhanced();let resolve,calls=0;global.fetch=()=>{calls++;return new Promise(r=>resolve=r)};
 const pending=ui.submit();await ui.submit();assert.equal(calls,1);
 resolve({status:409,ok:false});await pending;assert.equal(ui.button.disabled,true);
});

test('expired session preserves entries and offers sign-in in a separate tab instead of following login',async()=>{
 for(const response of [{status:200,ok:true,redirected:true,url:'https://example.invalid/login?next=x'}, {status:401,ok:false}]){
  const ui=enhanced('ko');let calls=0;global.fetch=async()=>{calls++;return response};
  await ui.submit();await ui.submit();assert.equal(calls,1);assert.deepEqual(ui.navigated,[]);
  assert.equal(ui.net.value,'3');assert.equal(ui.button.disabled,true);
  assert.match(ui.notice().textContent,/로그인이 만료/);
  const link=ui.notice().children[0];assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener');
  assert.equal(link.href,'/login?next=%2Fpacking-sync%2FPK-FAKE');
 }
});
test('unexpected redirected destinations never count as a saved Packing List',async()=>{
 const ui=enhanced();global.fetch=async()=>({status:200,ok:true,redirected:true,url:'https://other.invalid/edit-packing/PK-FAKE'});
 await ui.submit();assert.deepEqual(ui.navigated,[]);assert.equal(ui.button.disabled,true);
});
