const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../app/static/document_import.js'),'utf8');
const code=source.slice(source.indexOf('function updateTotal(){'),source.indexOf('function reviewIssues(){'));
function total(currency,values,ko=false){
 const rows=values.map(([q,p])=>({querySelector:s=>s==='b'?{}:{value:s.includes('quantity')?q:p}}));
 const els={items:{children:rows},fields:{querySelector:()=>({value:currency})},total:{},'item-count':{}};
 const ctx=vm.createContext({$:id=>els[id],ko,t:k=>k,updateReviewIssues(){}});vm.runInContext(code+'updateTotal();',ctx);
 return els.total.textContent;
}
test('unresolved currency or any missing number never presents zero or a partial total',()=>{
 for(const [currency,values] of [['',[['2','']]],['USD',[['','3']]],['USD',[['2','']]],['USD',[['2','3'],['4','']]],['USD',[]],['US',[['2','3']]]]){
  assert.ok(total(currency,values).endsWith('—'));
 }
});
test('explicit zero and corrected complete rows show totals; invalid values stay unresolved',()=>{
 assert.equal(total('USD',[['2','0']]),'total: USD 0');
 assert.equal(total('USD',[['2','3'],['4','6']]),'total: USD 30');
 assert.equal(total('USD',[['3','0.1']],true),'total: USD 0.3');
 for(const values of [[['-1','2']],[['2','NaN']],[['2','Infinity']],[['2','1e308']]])assert.ok(total('USD',values).endsWith('—'));
});
