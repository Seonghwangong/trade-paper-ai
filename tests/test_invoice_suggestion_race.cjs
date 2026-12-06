const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/static/invoice.html','utf8');
function setup(){
 const fields={};const field=id=>fields[id]??={value:'',children:[],replaceChildren(){this.children=[]},appendChild(n){this.children.push(n)}};
 const pending=[];const ctx={productSuggestVersion:0,document:{getElementById:field,createElement:()=>({addEventListener(){}})},calculateTotal(){},fetch:()=>new Promise(resolve=>pending.push(resolve)),encodeURIComponent};
 vm.createContext(ctx);for(const name of ['applyProduct','suggestProducts'])vm.runInContext(html.match(new RegExp('(?:async )?function '+name+'\\([^]*?\\n}'))[0],ctx);
 const respond=(index,name)=>pending[index]({ok:true,json:async()=>[{name}]});return{ctx,field,respond,pending};
}
test('late previous query cannot replace current product suggestions',async()=>{
 const s=setup();s.field('item1').value='Gloves';const first=s.ctx.suggestProducts();s.field('item1').value='Cups';const second=s.ctx.suggestProducts();
 s.respond(1,'Cups');await second;s.respond(0,'Gloves');await first;
 assert.equal(s.field('product-suggestions').children.length,1);assert.equal(s.field('product-suggestions').children[0].textContent,'Cups');
});
test('clearing or changing query during debounce rejects pending results',async()=>{
 for(const value of ['', 'Other']){const s=setup();s.field('item1').value='Gloves';const first=s.ctx.suggestProducts();s.field('item1').value=value;s.respond(0,'Gloves');await first;assert.equal(s.field('product-suggestions').children.length,0);}
});
test('choosing product invalidates even a same-name outstanding request',async()=>{
 const s=setup();s.field('item1').value='Gloves';const first=s.ctx.suggestProducts();s.ctx.applyProduct({name:'Gloves',unit_price:0,hs_code:'TEST'});s.respond(0,'Gloves');await first;
 assert.equal(s.field('product-suggestions').children.length,0);assert.equal(s.field('price1').value,0);assert.equal(s.field('hs1').value,'TEST');
});

test('failed or malformed suggestions preserve manual item values and can recover',async()=>{
 for(const response of [{ok:false,json:async()=>[{name:'Error payload'}]},{ok:true,json:async()=>({detail:'unavailable'})},{ok:true,json:async()=>null},{ok:true,json:async()=>{throw Error('invalid JSON')}}]){
  const s=setup();s.field('item1').value='Manual';s.field('price1').value='3';const first=s.ctx.suggestProducts();s.pending[0](response);await first;
  assert.equal(s.field('product-suggestions').children.length,0);assert.equal(s.field('item1').value,'Manual');assert.equal(s.field('price1').value,'3');
  const second=s.ctx.suggestProducts();s.respond(1,'Manual');await second;assert.equal(s.field('product-suggestions').children.length,1);
 }
});

test('network rejection does not escape the optional suggestions task',async()=>{
 const s=setup();s.field('item1').value='Manual';s.ctx.fetch=async()=>{throw Error('offline')};await s.ctx.suggestProducts();assert.equal(s.field('item1').value,'Manual');assert.equal(s.field('product-suggestions').children.length,0);
});
