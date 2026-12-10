/* Runs only against test_chat_browser.py's synthetic account/model. */
const {chromium}=require('@playwright/test');
const fs=require('node:fs');
const path=require('node:path');
(async()=>{
  const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773';
  const output=path.resolve(__dirname,'../runtime-ui-test/v12-completion');fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch({headless:true,channel:'msedge',args:['--no-proxy-server']});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1050}});
    const errors=[];page.on('pageerror',e=>errors.push(String(e)));
    if((await (await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Synthetic fixture required');
    const headers={'X-Stock-Client':'local-ui'};
    async function post(route,data){const r=await page.request.post(base+'/api/'+route,{headers,data});if(!r.ok())throw Error(await r.text());return r.json()}
    const priorTrades=await (await page.request.get(base+'/api/transactions')).json();
    for(const event of priorTrades){
      const removal=await post('transactions/delete-preview',{record_id:event.record_id});
      await post('transactions/confirm',{token:removal.token});
    }
    const session=await post('chat/sessions',{kind:'portfolio',temporary:true,title:'v1.2闭环验收'});
    const trade=await post('transactions/preview',{date:'2026-12-02',market:'SZ',kind:'stock',code:'000001',name:'合成证券',action:'buy',quantity:'100',amount:'1000.01',fee:'5.01',tax:'0.01'});
    await post('transactions/confirm',{token:trade.token});
    await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),session.id);await page.reload();
    await page.getByRole('button',{name:'对话助手'}).click();
    await page.getByRole('heading',{name:session.title,exact:true}).waitFor();
    async function send(text){
      await page.getByLabel('继续提问',{exact:true}).fill(text);await page.getByRole('button',{name:'发送',exact:true}).click();
      await page.waitForFunction(text=>[...document.querySelectorAll('.chat-turn')].some(t=>t.querySelector('.chat-user p')?.textContent===text&&/已完成|未完成|已停止/.test(t.querySelector('.chat-run > summary')?.textContent||'')),text);
    }
    await send('模拟限流');
    const resume=page.getByRole('button',{name:'继续未完成部分',exact:true});await resume.waitFor();
    await resume.click();
    await page.getByRole('heading',{name:'当前先核对持仓与复查条件',exact:true}).last().waitFor();
    let detail=await (await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
    if(detail.runs[0].status!=='completed'||detail.runs[0].budget.model_calls!==1||detail.runs[0].statistics.reuse_hits!==1)throw Error('Resume should reuse evidence and only regenerate answer');
    await page.screenshot({path:path.join(output,'resume-desktop.png'),fullPage:true});
    await send('查询交易和费用');
    await page.waitForFunction(()=>!document.querySelector('button[aria-label="停止回答"]'));
    const run=page.locator('.chat-run').last();await run.locator(':scope > summary').click();
    await run.locator('.chat-tool > summary').click();
    await page.getByText('所选范围合计：费用 5.01 元 · 税 0.01 元 · 资金变化 -1005.03 元',{exact:true}).waitFor();
    await send('启动分析，完成后返回聊天');
    await page.getByRole('heading',{name:'研究任务已完成，可查看结果',exact:true}).waitFor();
    await page.getByRole('button',{name:'解释结果',exact:true}).click();
    await page.waitForFunction(()=>!document.querySelector('button[aria-label="停止回答"]'));
    detail=await (await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
    if(detail.runs[0].tools[0].tool_name!=='report'||detail.runs[0].budget.model_calls!==1)throw Error('Explain must read report without launching research');
    if(detail.messages.filter(m=>{try{return !!JSON.parse(m.body).task_update}catch{return false}}).length!==1)throw Error('Task notification duplicated');
    await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
    await page.getByRole('heading',{name:'研究任务已完成，可查看结果',exact:true}).waitFor();
    await page.setViewportSize({width:390,height:844});
    await page.locator('.chat-transcript').evaluate(el=>{el.scrollTop=el.scrollHeight});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
    await page.screenshot({path:path.join(output,'completion-mobile.png'),fullPage:true});
    // A report selected on another page is visibly attached and read on send.
    await page.evaluate(()=>{localStorage.setItem('stock-chat-target','@portfolio');localStorage.setItem('stock-chat-report','analysis:browser-completion');window.dispatchEvent(new Event('stock-open-chat'))});
    await page.getByText('已带入所选研究报告，发送问题时会读取该报告。',{exact:false}).waitFor();
    await send('解释所选报告的依据');
    await page.waitForFunction(()=>!document.querySelector('button[aria-label="停止回答"]'));
    if(errors.length)throw Error(errors.join('\n'));
    fs.writeFileSync(path.join(output,'browser-result.json'),JSON.stringify({passed:true,checks:['one-click resume','successful evidence reused','one model answer call','transaction card and Decimal totals','automatic task result delivery','explicit explanation without relaunch','task notice exactly once','reload persistence','selected report context','desktop and mobile'],pageErrors:errors},null,2));
    console.log('v1.2 completion browser acceptance passed');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
