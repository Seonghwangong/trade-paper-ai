const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/static/invoice.html','utf8');
const source=html.match(/async function loadProducts\([^]*?\n}/)[0];
function fixture(fetch){
 const elements={};const field=id=>elements[id]??={value:'typed',children:[],set innerHTML(v){this.children=[]},appendChild(n){this.children.push(n)},replaceChildren(...nodes){this.children=nodes}};
 const ctx={fetch,products:[],document:{getElementById:field,createElement:()=>({})}};vm.createContext(ctx);vm.runInContext(source,ctx);return {ctx,field};
}
test('unavailable optional catalog preserves manual entry and allows following initialization',async()=>{
 for(const fetch of [async()=>{throw Error('offline')},async()=>({ok:false,json:async()=>[{name:'Error payload'}]}),async()=>({ok:true,json:async()=>null}),async()=>({ok:true,json:async()=>({detail:'unavailable'})})]){
  const f=fixture(fetch);f.field('item1').value='Manual gloves';let next=false;
  await f.ctx.loadProducts();next=true;
  assert.equal(f.field("product-load-status").hidden,false);assert.match(f.field("product-load-status").textContent,/Enter item details/);
  assert(next);assert.equal(f.field('item1').value,'Manual gloves');assert.equal(f.ctx.products.length,0);assert.equal(f.field('product1').children.length,0);assert.equal(f.field('product-name-options').children.length,0);
 }
});
test('valid product labels and values remain available',async()=>{
 const f=fixture(async()=>({ok:true,json:async()=>[{name:'Gloves',hs_code:'TEST',origin:'Fictional',unit:'PAIR'}]}));await f.ctx.loadProducts();
 assert.equal(f.field('product1').children[0].textContent,'Gloves · HS TEST · Fictional · PAIR');assert.equal(f.field('product-name-options').children[0].value,'Gloves');
});

test('catalog message is Korean when requested and disappears after a successful empty list',async()=>{
 const f=fixture(async()=>({ok:false}));f.ctx.document.documentElement={lang:'ko'};await f.ctx.loadProducts();assert.match(f.field('product-load-status').textContent,/직접 입력/);assert.equal(f.field('product-load-status').hidden,false);
 f.ctx.fetch=async()=>({ok:true,json:async()=>[]});await f.ctx.loadProducts();assert.equal(f.field('product-load-status').hidden,true);assert.equal(f.field('product-load-status').textContent,'');
});
