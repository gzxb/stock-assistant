/* Only run against the synthetic browser fixture. */
const {chromium}=require('@playwright/test');const fs=require('node:fs');const path=require('node:path');
(async()=>{
 const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773',out=path.resolve(__dirname,'../runtime-ui-test/v12-batch1');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(String(e)));
  if((await(await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Synthetic fixture required');
  const headers={'X-Stock-Client':'local-ui'};
  const cash=await(await page.request.get(base+'/api/funds-estimate')).json();
  const funds=await page.request.post(base+'/api/funds-estimate',{headers,data:{amount:'1000.10',expected_cash_version:cash.current_cash_version,expected_transaction_version:cash.current_transaction_version,expected_fund_execution_version:cash.current_fund_execution_version}});if(!funds.ok())throw Error(await funds.text());
  const session=await(await page.request.post(base+'/api/chat/sessions',{headers,data:{kind:'portfolio',temporary:true,title:'预算计算验收'}})).json();
  await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),session.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
  await page.getByRole('heading',{name:session.title,exact:true}).waitFor();
  await page.getByLabel('处理方式',{exact:true}).selectOption('explain');
  await page.getByLabel('继续提问',{exact:true}).fill('请做预算比较，核对缺口。');await page.getByRole('button',{name:'发送',exact:true}).click();
  await page.getByRole('heading',{name:'预算比较已完成',exact:true}).waitFor();await page.getByRole('button',{name:'发送',exact:true}).waitFor();
  await page.getByText(/所列预计支出对应缺口为0.01 元/).waitFor();
  await page.locator('.chat-run > summary').last().click();
  const calc=page.locator('.chat-tool').filter({has:page.locator('summary').filter({hasText:'金额计算'})});await calc.locator(':scope > summary').click();
  await calc.getByText('预算缺口：0.01 元',{exact:true}).waitFor();
  await calc.locator('.chat-calculation > details > summary').click();
  await calc.getByText(/支出|方案预计买入支出/).first().waitFor();
  const run=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();if(run.runs[0].budget.research!==0)throw Error('Calculator launched research');
  await page.screenshot({path:path.join(out,'calculation-desktop.png'),fullPage:true});
  await page.setViewportSize({width:390,height:844});await calc.scrollIntoViewIfNeeded();
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
  const box=await page.locator('.chat-input-box').boundingBox();if(!box||box.y+box.height>844)throw Error('Composer hidden');
  await page.screenshot({path:path.join(out,'calculation-mobile.png'),fullPage:true});
  if(errors.length)throw Error(errors.join('\n'));
  fs.writeFileSync(path.join(out,'browser-result.json'),JSON.stringify({passed:true,checks:['Decimal budget shortfall','inline verified numeric result','calculation card and input provenance','no research launch','desktop and mobile'],pageErrors:errors},null,2));console.log('Calculation browser acceptance passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
