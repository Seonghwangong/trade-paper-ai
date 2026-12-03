const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/static/invoice.html','utf8');
const source=html.match(/async function loadCompany\([^]*?\n}/)[0];
test('company options retain literal names and values for single and multiple sellers',async()=>{
 for(const names of [['Seller <West> &copy; & Co.'],['Other','Seller <West> &copy; & Co.']]){
  const options=[],select={value:'',set innerHTML(v){options.length=0},appendChild(o){options.push(o)}};
  let selected=0;
  const ctx={fetch:async()=>({json:async()=>names.map(name=>({name}))}),companies:[],document:{getElementById:()=>select,createElement:()=>({})},getPiNoFromUrl:()=>'',selectSeller:()=>selected++};
  vm.createContext(ctx);vm.runInContext(source,ctx);await ctx.loadCompany();
  assert.equal(options.length,names.length);
  names.forEach((name,index)=>{assert.equal(options[index].textContent,name);assert.equal(String(options[index].value),String(index));});
  assert.equal(selected,names.length===1?1:0);
 }
});
