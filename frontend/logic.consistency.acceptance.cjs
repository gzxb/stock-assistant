/* Run only against test_chat_browser.py ... logic; no paid models. */
const {chromium,expect}=require('@playwright/test');
const fs=require('node:fs'),path=require('node:path');
(async()=>{
 const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18774',out=path.resolve(__dirname,'../runtime-ui-test/logic-consistency');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}}),errors=[];page.on('pageerror',e=>errors.push(String(e)));
  if((await(await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Synthetic fixture required');
  const headers={'X-Stock-Client':'local-ui'};
  const post=async(url,data)=>{const r=await page.request.post(base+'/api/'+url,{headers,data});if(!r.ok())throw Error(await r.text());return r.json()};
  const s=await post('chat/sessions',{kind:'portfolio',temporary:true,title:'逻辑一致性验收'});
  const run=await post('chat/sessions/'+s.id+'/messages',{text:'解释所选方案',request_id:'logic-selected-plan',report_task_id:'plan:current-synthetic',answer_only:true});
  await expect.poll(async()=> (await(await page.request.get(base+'/api/chat/runs/'+run.id)).json()).status).toBe('completed');
  await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),s.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
  await page.getByRole('heading',{name:s.title,exact:true}).waitFor();
  await page.locator('.chat-run > summary').last().click();
  const report=page.locator('.chat-tool').filter({has:page.locator('summary').filter({hasText:'所选报告'})});await report.locator(':scope > summary').click();
  await expect(report.getByText('预计买入支出 200 元 · 剩余资金 9800 元',{exact:true})).toBeVisible();
  await expect(report.locator('p').filter({hasText:'公开规则显示暂停申购'})).toBeVisible();
  await expect(report.locator('p').filter({hasText:'当前存在申购阻断'})).toBeVisible();
  await page.screenshot({path:path.join(out,'current-plan-desktop.png'),fullPage:true});
  await page.setViewportSize({width:390,height:844});await report.scrollIntoViewIfNeeded();
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
  await page.screenshot({path:path.join(out,'current-plan-mobile.png'),fullPage:true});
  await page.setViewportSize({width:1440,height:1050});
  await page.getByLabel('继续提问',{exact:true}).fill('分析完成后告诉我');await page.getByRole('button',{name:'发送',exact:true}).click();
  await expect(page.getByRole('heading',{name:'研究部分完成，存在缺项，请查看原因',exact:true})).toBeVisible({timeout:15000});
  await expect(page.getByText('状态：部分完成，存在缺项',{exact:true})).toBeVisible();
  await page.screenshot({path:path.join(out,'partial-completion.png'),fullPage:true});
  // Verify homepage consumes completeness separately from task lifecycle.
  await page.route('**/api/dashboard*',async route=>{
   const r=await route.fetch(),v=await r.json();v.latest=[{id:'partial-synthetic',purpose:'analysis',status:'completed',result_status:'partial',time:new Date().toISOString()}];v.stale=1;await route.fulfill({response:r,json:v});
  });
  await page.getByRole('button',{name:'今日概览'}).click();
  await expect(page.getByText(/有 1 项估值仅供历史参考/)).toBeVisible();await expect(page.getByText(/手动分析.*部分完成，存在缺项/)).toBeVisible();
  await page.screenshot({path:path.join(out,'dashboard-validity.png'),fullPage:true});
  if(errors.length)throw Error(errors.join('\n'));
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({passed:true,checks:['current execution amount','fund execution blocker','partial completion notification','dashboard completeness','desktop and mobile'],pageErrors:errors},null,2));
  console.log('Logic consistency browser acceptance passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
