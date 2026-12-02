/* Run with node tests/test_packing_party_selects.js (or JavaScriptCore jsc). */
const isNode = typeof require === "function";
const read = isNode ? p => require("node:fs").readFileSync(p, "utf8") : readFile;
const source = read("app/static/packing.html");
const inline = source.match(/<script>\s*(let products = [\s\S]*?)<\/script>/)[1];
const log = isNode ? console.log : print;
function assert(ok, message) { if (!ok) throw new Error(message); }
function setup(responses) {
    const elements = {};
    function element() { return {value:"", children:[], _html:"",
        set innerHTML(value) { this._html=value; this.children=[]; },
        get innerHTML() { return this._html; },
        appendChild(child) { this.children.push(child); }}; }
    for (const id of ["items_area","productSelect","sellerCompanySelect","buyerCompanySelect","seller","seller_address",
        "seller_email","seller_phone","buyer","buyer_address","buyer_email","invoice_no"])
        elements[id] = element();
    const requests=[], events=[], window={location:{search:""}};
    const document={getElementById:id=>elements[id], querySelector:s=>elements[s.slice(1)],
        querySelectorAll:s=>s===".productSelect"?[elements.productSelect]:[], createElement:()=>element(), dispatchEvent:e=>events.push(e.type)};
    const fetch=async url=>{
        requests.push(url); const response=responses[url];
        if(response instanceof Error) throw response;
        if(typeof response === "function") return response();
        return {ok:response?.ok!==false,json:async()=>response?.data};
    };
    const Event=function(type){this.type=type};
    const api = new Function("document","fetch","window","Event",inline+
        ";addItem=()=>{};return {loadInvoiceData,getPackingData,loadProducts,loadInvoiceOptions,loadCompanies,loadBuyers:typeof loadBuyers === 'function' ? loadBuyers : async()=>{},selectSellerCompany,selectBuyerCompany};"
    )(document,fetch,window,Event);
    return {api,elements,requests,events,window};
}
const company={name:"Exporter",address:"Seller address",email:"seller@example.invalid"};
const buyer={name:"Customer",address:"Buyer address",email:"buyer@example.invalid"};
async function main(){
    let count=0;
    async function test(name, fn){await fn();count++;log("PASS "+name);}
    await test("seller and buyer use their own account-scoped lists",async()=>{
        const s=setup({"/company-data":{data:company},"/buyer-data":{data:[buyer]}});
        await s.api.loadCompanies();await s.api.loadBuyers();
        assert(s.requests.join(",")==="/company-data,/buyer-data","wrong endpoint");
        assert(s.elements.sellerCompanySelect.children[0].textContent==="Exporter","wrong seller");
        assert(s.elements.buyerCompanySelect.children[0].textContent==="Customer","wrong buyer");
        s.elements.sellerCompanySelect.value="0";s.api.selectSellerCompany();
        s.elements.buyerCompanySelect.value="0";s.api.selectBuyerCompany();
        assert(s.elements.seller.value==="Exporter","seller overwritten");
        assert(s.elements.buyer.value==="Customer","buyer selection not applied");
        assert(s.elements.buyer_address.value==="Buyer address","buyer address lost");
        assert(s.elements.buyer_email.value==="buyer@example.invalid","buyer email lost");
        assert(s.events.length===2 && s.events.every(x=>x==="tp:prefill-complete"),"draft event missing");
    });
    await test("loading or placeholder selection preserves invoice-derived and edited fields",async()=>{
        const s=setup({"/buyer-data":{data:[buyer]}});
        s.elements.buyer.value="Invoice snapshot";s.elements.buyer_address.value="Historical address";
        s.elements.buyer_email.value="snapshot@example.invalid";
        await s.api.loadBuyers();s.api.selectBuyerCompany();
        assert(s.elements.buyer.value==="Invoice snapshot","snapshot replaced automatically");
        assert(s.elements.buyer_address.value==="Historical address","address replaced automatically");
        assert(s.elements.buyer_email.value==="snapshot@example.invalid","email replaced automatically");
        assert(s.events.length===0,"loading must not trigger field change");
    });
    await test("master names are rendered as text, including markup and ampersands",async()=>{
        const name='<img src=x onerror=alert(1)> & Buyer';
        const s=setup({"/buyer-data":{data:[{name}]},"/company-data":{data:{name}}});
        await s.api.loadBuyers();await s.api.loadCompanies();
        for(const id of ["buyerCompanySelect","sellerCompanySelect"]){
            assert(!s.elements[id].innerHTML.includes("<img"),"name parsed as markup");
            assert(s.elements[id].children[0].textContent===name,"name changed");
        }
    });
    await test("unavailable or malformed buyer lists preserve existing form values",async()=>{
        for(const response of [new Error("offline"),{ok:false,data:[buyer]},
            {data:{detail:"Login required"}},{data:null},{data:[]}]){
            const s=setup({"/buyer-data":response});s.elements.buyer.value="Existing buyer";
            await s.api.loadBuyers();
            assert(s.elements.buyerCompanySelect.children.length===0,"invalid options shown");
            assert(s.elements.buyer.value==="Existing buyer","failure cleared buyer");
        }
    });
    await test("skipping invalid records preserves the selected record index",async()=>{
        const s=setup({"/buyer-data":{data:[null,{},buyer]}});
        await s.api.loadBuyers();
        assert(s.elements.buyerCompanySelect.children.length===1,"invalid record displayed");
        assert(s.elements.buyerCompanySelect.children[0].value==="2","index changed");
        s.elements.buyerCompanySelect.value="2";s.api.selectBuyerCompany();
        assert(s.elements.buyer.value==="Customer","wrong record selected");
    });
    await test("page initialization loads buyers before invoice prefill",async()=>{
        const s=setup({});
        const init=s.window.onload.toString();
        assert(init.includes("await loadBuyers()"),"buyer list never loaded");
        assert(init.indexOf("await loadBuyers()")<init.indexOf("loadInvoiceData()"),"prefill order changed");
    });
    await test("invoice option labels preserve literal buyer text and source values",async()=>{
        const name='Buyer <West> &copy; & Co.';
        const s=setup({"/invoices":{data:[{invoice_no:"INV-1",buyer:name},{invoice_no:"INV-2"}]}});
        s.elements.buyer.value="Manual buyer";
        await s.api.loadInvoiceOptions();
        const options=s.elements.invoice_no.children;
        assert(options.length===2,"invoice options missing");
        assert(options[0].value==="INV-1","source invoice value changed");
        assert(options[0].textContent==="INV-1 - "+name,"buyer text interpreted as HTML");
        assert(options[1].textContent==="INV-2 - ","empty buyer label changed");
        assert(!s.elements.invoice_no.innerHTML.includes("<West>"),"buyer markup inserted");
        assert(s.elements.buyer.value==="Manual buyer","loading options changed party fields");
    });
    await test("unavailable product catalog leaves manual and invoice work usable",async()=>{
        for(const response of [new Error("offline"),{ok:false,data:[{name:"Stale error payload"}]},
            {data:{detail:"Unavailable"}},{data:null}]){
            const s=setup({"/product-data":response,"/invoices":{data:[{invoice_no:"INV-1",buyer:"Buyer"}]}});
            s.elements.buyer.value="Invoice buyer";
            await s.api.loadProducts();
            await s.api.loadInvoiceOptions();
            assert(s.elements.productSelect.children.length===0,"invalid catalog choices displayed");
            assert(s.elements.invoice_no.children[0].value==="INV-1","invoice loading interrupted");
            assert(s.elements.buyer.value==="Invoice buyer","catalog failure replaced party fields");
        }
    });
    await test("valid saved product choices still load with their explicit labels",async()=>{
        const s=setup({"/product-data":{data:[{name:"Gloves",hs_code:"TEST",origin:"Fictional",unit:"PAIR"}]}});
        await s.api.loadProducts();
        assert(s.elements.productSelect.children[0].value==="0","product choice index changed");
        assert(s.elements.productSelect.children[0].textContent==="Gloves · HS TEST · Fictional · PAIR","product label changed");
    });
    await test("invalid product records do not block invoice loading or valid choices",async()=>{
        const s=setup({"/product-data":{data:[null,{name:"Gloves",unit:"PAIR"},false,{},"invalid"]},"/invoices":{data:[{invoice_no:"SAFE",buyer:"Buyer"}]}});
        await s.api.loadProducts();await s.api.loadInvoiceOptions();
        const options=s.elements.productSelect.children;
        assert(options.length===1,"invalid product became a selectable choice");
        assert(options[0].value==="1","valid product index changed");
        assert(options[0].textContent==="Gloves · PAIR","valid product label changed");
        assert(s.elements.invoice_no.children[0].value==="SAFE","invoice initialization stopped");
    });
    await test("late invoice selection responses cannot overwrite a newer choice",async()=>{
        const pending=[];
        const s=setup({"/invoices":()=>new Promise(resolve=>pending.push(resolve))});
        const rows=[{invoice_no:"A",buyer:"Buyer A",items:[]},{invoice_no:"B",buyer:"Buyer B",items:[]}];
        s.elements.invoice_no.value="A";const first=s.api.loadInvoiceData();
        s.elements.invoice_no.value="B";const second=s.api.loadInvoiceData();
        pending[1]({json:async()=>rows});await second;
        pending[0]({json:async()=>rows});await first;
        assert(s.elements.buyer.value==="Buyer B","old response overwrote newer buyer");
        assert(s.api.getPackingData().invoice_no==="B","source invoice identity diverged");
        assert(s.events.length===1,"stale response emitted prefill event");
    });
    await test("clearing invoice choice invalidates an outstanding response",async()=>{
        let resolve;
        const s=setup({"/invoices":()=>new Promise(done=>{resolve=done})});
        s.elements.buyer.value="Manual buyer";
        s.elements.invoice_no.value="A";const first=s.api.loadInvoiceData();
        s.elements.invoice_no.value="";await s.api.loadInvoiceData();
        resolve({json:async()=>[{invoice_no:"A",buyer:"Buyer A",items:[]}]});await first;
        assert(s.elements.buyer.value==="Manual buyer","cleared choice changed manual fields");
        assert(s.api.getPackingData().invoice_no==="","cleared source restored");
        assert(s.events.length===0,"cleared choice emitted prefill event");
    });
    await test("A to B to A uses only the latest request for A",async()=>{
        const pending=[];
        const s=setup({"/invoices":()=>new Promise(resolve=>pending.push(resolve))});
        s.elements.invoice_no.value="A";const first=s.api.loadInvoiceData();
        s.elements.invoice_no.value="B";const second=s.api.loadInvoiceData();
        s.elements.invoice_no.value="A";const third=s.api.loadInvoiceData();
        pending[2]({json:async()=>[{invoice_no:"A",buyer:"Current A",items:[]}]});await third;
        pending[0]({json:async()=>[{invoice_no:"A",buyer:"Stale A",items:[]}]});await first;
        pending[1]({json:async()=>[{invoice_no:"B",buyer:"Buyer B",items:[]}]});await second;
        assert(s.elements.buyer.value==="Current A","stale request replaced latest data");
        assert(s.api.getPackingData().invoice_no==="A","current source changed");
        assert(s.events.length===1,"stale requests emitted prefill events");
    });
    log(count+" tests passed");
}
main().catch(error=>{log("FAIL "+String(error)+"\n"+String(error.stack||""));if(isNode) process.exitCode=1;else quit(1);});
