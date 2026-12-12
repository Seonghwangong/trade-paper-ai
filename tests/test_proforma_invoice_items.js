/* Run with node tests/test_proforma_invoice_items.js or JavaScriptCore jsc. */
const node = typeof require === "function";
const read = node ? p=>require("node:fs").readFileSync(p,"utf8") : readFile;
const output = node ? console.log : print;
const html=read("app/static/invoice.html");
function assert(ok,message){if(!ok)throw Error(message);}
function fixture(payload, responseFactory){
  const elements={},requests=[];
  function element(tag="input"){
    return {tag,value:"",children:[],attrs:{},style:{},required:false,type:"text",scrollIntoView(){},
      appendChild(n){this.children.push(n);},replaceChildren(...n){this.children=n;},
      setAttribute(k,v){this.attrs[k]=v;},addEventListener(){},
      querySelector(selector){const key=selector.match(/data-invoice-field="([^"]+)"/)[1];return this.children.find(c=>c.attrs["data-invoice-field"]===key);},
      reportValidity(){return (!this.required || String(this.value)!=="") &&
        (this.type!=="number" || (Number.isFinite(Number(this.value)) && Number(this.value)>=0));}
    };
  }
  for(const id of ["currency","seller","seller_address","seller_email","seller_phone","buyer","buyer_address","buyer_email",
      "item1","hs1","origin1","unit1","qty1","price1","total","invoice-extra-items","proforma-load-status"])elements[id]=element();
  const document={documentElement:{lang:"ko"},getElementById:id=>elements[id],createElement:element,
    querySelectorAll(selector){
      const rows=elements["invoice-extra-items"].children;
      const inputs=rows.flatMap(r=>r.children.filter(c=>c.tag==="input"));
      if(selector==="#invoice-extra-items input") return inputs;
      if(selector==="#invoice-extra-items .invoice-extra-item") return rows;
      return Object.values(elements).concat(inputs);
    }};
  const parts=["getItems","calculateTotal","renderProformaItems","validateInvoiceItemFields","loadProformaPrefill"]
    .map(name=>name==="getItems" ? html.match(/function getItems\([^]*?(?=\nfunction calculateTotal)/)[0] : (html.match(new RegExp("(?:async )?function "+name+"\\([^]*?\\n}"))?.[0]||"")).join("\n");
  const api=new Function("document","fetch","companies","getPiNoFromUrl",parts+
    ";return {getItems,calculateTotal,loadProformaPrefill,validate:typeof validateInvoiceItemFields==='function'?validateInvoiceItemFields:()=>true};"
  )(document,async url=>{requests.push(url);return responseFactory ? responseFactory() : {ok:true,json:async()=>payload};},[],()=>"PI-FICTIONAL");
  return {api,elements,requests,document};
}

function bindCompletion(f){
 const calls=[],errors=[];
 for(const id of ["complete-invoice","completed-invoice-pdf","include-signature"])
   f.elements[id]=f.document.createElement("div");
 const window={location:{search:"?pi_no=PI-FICTIONAL"},URL:{createObjectURL:()=>"blob:fictional"}};
 class Params {get(key){return key==="pi_no"?"PI-FICTIONAL":null;}}
 const fetch=async(url,opts)=>{
   calls.push({url,opts});
   if(url==="/invoice")return {ok:true,status:200,json:async()=>({invoice_no:"INV-FICTIONAL"})};
   return {ok:true,headers:{get:()=>"application/pdf"},blob:async()=>({size:20})};
 };
 new Function("window","document","fetch","getItems","validateInvoiceItemFields","URLSearchParams","loadProformaPrefill",
   "clearWorkflowMessage","showWorkflowError","workflowErrorMessage","workflowMessageArea",
   "showShipmentReturn","showInvoiceNextActions",read("app/static/invoice-complete.js"))(
   window,f.document,fetch,f.api.getItems,f.api.validate,Params,f.api.loadProformaPrefill,()=>{},m=>errors.push(m),
   async()=>"error",()=>f.document.createElement("div"),()=>{},()=>{});
 return {window,calls,errors};
}

const sample={seller:"Exporter",buyer:"Buyer",buyer_address:"Address",buyer_email:"buyer@example.invalid",currency:"EUR",
  items:[{name:"First",qty:"2",unit_price:"3",hs_code:"111111",origin:"KR",unit:"PCS"},
    {name:"Second",qty:"4",unit_price:"5",hs_code:"222222",origin:"JP",unit:"KG"},
    {name:"Third",quantity:0,unit_price:0,hs_code:"333333",origin:"US",unit:"BOX"}]};
async function run(){
 let count=0;async function test(name,fn){await fn();count++;output("PASS "+name);}
 await test("all PI items and their trade fields reach the Invoice payload in order",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();const items=f.api.getItems();
   assert(items.length===3,"later PI items lost");
   assert(items.map(i=>i.name).join(",")==="First,Second,Third","order changed");
   assert(items[1].quantity===4 && items[1].unit_price===5,"values changed");
   assert(items[1].hs_code==="222222" && items[1].origin==="JP" && items[1].unit==="KG","trade fields lost");
   assert(items[0].origin==="KR" && items[0].unit==="PCS","first item origin/unit lost");
   assert(items[2].quantity===0 && items[2].unit_price===0,"explicit zero lost");
   assert(f.elements.total.textContent==="Total: EUR 26","total excludes rows");
   assert(f.api.validate(),"valid rows rejected");
   assert(f.requests.length===1 && f.requests[0]==="/proforma-data/PI-FICTIONAL","unexpected request");
 });
 await test("edits to a later item change both payload and total",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();
   const row=f.elements["invoice-extra-items"].children[0];
   row.querySelector('[data-invoice-field="quantity"]').value="7";
   f.api.calculateTotal();assert(f.api.getItems()[1].quantity===7,"edited quantity ignored");
   assert(f.elements.total.textContent==="Total: EUR 41","edited total stale");
 });
 await test("missing quantity and price stay blank, and block completion instead of becoming zero",async()=>{
   const p={...sample,items:[sample.items[0],{name:"Needs review"}]};
   const f=fixture(p);await f.api.loadProformaPrefill();
   assert(f.api.getItems()[1].quantity==="" && f.api.getItems()[1].unit_price==="","missing values invented");
   assert(!f.api.validate(),"incomplete item accepted");
 });
 await test("later blank names and negative numbers fail validation",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();
   const row=f.elements["invoice-extra-items"].children[0];
   row.querySelector('[data-invoice-field="name"]').value="";
   assert(!f.api.validate(),"blank name accepted");
   row.querySelector('[data-invoice-field="name"]').value="Second";
   row.querySelector('[data-invoice-field="quantity"]').value="-1";
   assert(!f.api.validate(),"negative quantity accepted");
 });
 await test("one-item PI stays one item and preserves explicit zero",async()=>{
   const f=fixture({...sample,items:[{name:"Free sample",qty:0,unit_price:0,origin:"KR",unit:"PCS"}]});
   await f.api.loadProformaPrefill();
   assert(f.api.getItems().length===1,"extra rows invented");
   assert(String(f.elements.qty1.value)==="0" && String(f.elements.price1.value)==="0","zero erased");
 });
 await test("reloading the same PI does not duplicate rows; field names support draft capture",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();await f.api.loadProformaPrefill();
   assert(f.api.getItems().length===3,"duplicate rows");
   const row=f.elements["invoice-extra-items"].children[0];
   assert(row.querySelector('[data-invoice-field="quantity"]').name==="extra_quantity","draft field key missing");
   assert(row.children[0].textContent==="품목 2","Korean heading missing");
 });
 await test("record text is assigned as a field value, never parsed as markup",async()=>{
   const name='<img src=x onerror=alert(1)> & brackets';
   const f=fixture({...sample,items:[sample.items[0],{name,qty:"1",unit_price:"1"}]});await f.api.loadProformaPrefill();
   assert(f.api.getItems()[1].name===name,"literal value changed");
   assert(f.elements["invoice-extra-items"].children[0].children.every(c=>c.tag==="input" || c.tag==="label" || c.tag==="h2"),"markup injected");
 });
 await test("single-row manual creation retains its existing payload shape",async()=>{
   const f=fixture(sample);f.elements.item1.value="Manual";f.elements.qty1.value="3";f.elements.price1.value="4";
   const items=f.api.getItems();assert(items.length===1 && items[0].quantity===3 && items[0].unit_price===4,"manual path regressed");
 });

 await test("Complete Invoice sends every reviewed item once, then opens saved PDF",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();const c=bindCompletion(f);
   await c.window.saveInvoice();await c.window.saveInvoice();
   assert(c.errors.length===0,"completion reported error");
   assert(c.calls.filter(x=>x.url==="/invoice").length===1,"duplicate save");
   const data=JSON.parse(c.calls[0].opts.body);
   assert(data.items.length===3 && data.items[1].quantity===4,"saved payload lost rows");
   assert(data.pi_no==="PI-FICTIONAL","source reference lost");
   assert(c.calls[1].url==="/invoice-pdf/INV-FICTIONAL","wrong PDF requested");
 });
 await test("Complete Invoice does not send incomplete additional items",async()=>{
   const f=fixture({...sample,items:[sample.items[0],{name:"Missing numbers"}]});
   await f.api.loadProformaPrefill();const c=bindCompletion(f);await c.window.saveInvoice();
   assert(c.calls.length===0,"incomplete document was sent");
   assert(c.errors.length===1,"missing review guidance");
 });
 await test("PI failures show recovery guidance, preserve typed data and block readiness",async()=>{
   for(const factory of [()=>({ok:false}),()=>{throw Error('offline')},()=>({ok:true,json:async()=>{throw Error('bad JSON')}})]){
     const f=fixture(sample,factory);f.elements.item1.value="Typed item";await f.api.loadProformaPrefill();
     assert(f.api.loadProformaPrefill.ready===false,"failed source became ready");
     assert(f.elements.item1.value==="Typed item","failed fetch replaced typed item");
     assert(f.elements["proforma-load-status"].hidden===false,"failure notice missing");
     assert(f.elements["proforma-load-status"].textContent.includes("새로고침"),"recovery action missing");
   }
 });
 await test("successful PI load clears the source status",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();assert(f.elements["proforma-load-status"].hidden===true,"loading notice persisted");assert(f.elements["proforma-load-status"].textContent==="","stale failure message persisted");
 });
 await test("missing numeric values never display a confirmed zero or partial total",async()=>{
   for(const items of [[{name:'First',qty:'',unit_price:'3'}],[sample.items[0],{name:'Later',qty:'4',unit_price:''}],[sample.items[0],{name:'Later',qty:'',unit_price:'5'}]]){
     const f=fixture({...sample,items});await f.api.loadProformaPrefill();
     assert(f.elements.total.textContent.includes('—'),"missing value shown as confirmed total");
     assert(f.elements.total.textContent.includes('수량과 단가'),"next action missing");
   }
 });
 await test("explicit zero produces a confirmed zero total",async()=>{
   const f=fixture({...sample,items:[{name:'Free sample',qty:0,unit_price:0}]});await f.api.loadProformaPrefill();assert(f.elements.total.textContent==='Total: EUR 0',"explicit zero treated as missing");
 });
 await test("whitespace-only later item names block completion and preserve reviewed rows",async()=>{
   const f=fixture(sample);await f.api.loadProformaPrefill();const row=f.elements["invoice-extra-items"].children[0];row.querySelector('[data-invoice-field="name"]').value="   ";
   assert(!f.api.validate(),"native required accepted whitespace-only name");
   const c=bindCompletion(f);await c.window.saveInvoice();assert(c.calls.length===0,"whitespace row submitted");assert(f.elements.item1.value==="First","first row changed");assert(String(row.querySelector('[data-invoice-field="quantity"]').value)==="4","quantity changed");
   row.querySelector('[data-invoice-field="name"]').value="Second";await c.window.saveInvoice();assert(c.calls.filter(r=>r.url==="/invoice").length===1,"correction failed");
 });
 await test("negative quantities and prices never display a confirmed total",async()=>{
   for(const items of [[{name:'First',qty:-1,unit_price:3}],[{name:'First',qty:2,unit_price:-3}],[sample.items[0],{name:'Later',qty:-4,unit_price:5}]]){
     const f=fixture({...sample,items});await f.api.loadProformaPrefill();assert(f.elements.total.textContent.includes('—'),"negative input displayed a confirmed total");assert(f.elements.total.textContent.includes('확인'),"correction action missing");
   }
 });
 output(count+" tests passed");
}
run().catch(e=>{output("FAIL "+String(e)+"\n"+String(e.stack||""));if(node)process.exitCode=1;else quit(1);});
