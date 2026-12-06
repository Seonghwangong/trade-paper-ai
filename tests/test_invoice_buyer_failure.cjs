const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/static/invoice.html','utf8');const source=html.match(/async function loadBuyers\([^]*?\n}/)[0];
test('optional buyer list failures preserve entered parties and permit following initialization',async()=>{
 for(const fetch of [async()=>{throw Error('offline')},async()=>({ok:false,json:async()=>[{name:'Error payload'}]}),async()=>({ok:true,json:async()=>({detail:'unavailable'})}),async()=>({ok:true,json:async()=>null})]){
  const fields={buyer:{value:'Manual Buyer'},buyer_email:{value:'manual@example.invalid'}};
  const field=id=>fields[id]??={children:[],set innerHTML(v){this.children=[]},appendChild(n){this.children.push(n)}};
  const ctx={fetch,buyers:[],document:{getElementById:field,createElement:()=>({})}};vm.createContext(ctx);vm.runInContext(source,ctx);await ctx.loadBuyers();
  assert.equal(ctx.buyers.length,0);assert.equal(field('buyer').value,'Manual Buyer');assert.equal(field('buyer_email').value,'manual@example.invalid');assert.equal(field('buyerCompanySelect').children.length,0);
 }
});
