// F01/F02/F04/F05: real UI with a temporary, offline-only review fixture.
const {chromium,expect}=require('@playwright/test');
const fs=require('node:fs'),path=require('node:path');
(async()=>{
 const base=process.env.REVIEW_TEST_URL||'http://127.0.0.1:18779';
 const out=path.resolve(__dirname,'../runtime-ui-test/review-events');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
 const results={},errors=[];
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});
  page.on('pageerror',error=>errors.push(String(error)));
  const get=async endpoint=>(await page.request.get(base+'/api/'+endpoint)).json();
  const post=async(endpoint,data)=>{
   const response=await page.request.post(base+'/api/'+endpoint,{headers:{'X-Stock-Client':'local-ui'},data});
   expect(response.ok(),await response.text()).toBeTruthy();return response.json();
  };
  if((await get('model')).model!=='offline-mock')throw Error('Offline fixture required');
  const initial=await get('alerts');
  await post('alerts/rules',{expected_version:initial.rules_version,rules:[{market:'SZ',kind:'stock',code:'000001',direction:'above',threshold:'11',enabled:true}]});
  await page.clock.install();await page.goto(base);
  const nav=async name=>page.locator('nav').getByRole('button',{name}).click();
  await nav(/价格提醒/);
  const price=()=>page.getByLabel('价格（元）',{exact:true});
  const poll=async()=>{
   const response=page.waitForResponse(r=>r.url()===base+'/api/alerts'&&r.request().method()==='GET');
   await page.clock.fastForward(21000);await response;
   // A subsequent assertion retries until React has applied this response.
  };
  await expect(price()).toHaveValue('11');
  await price().fill('12.34');await poll();await expect(price()).toHaveValue('12.34');
  await page.getByRole('button',{name:'＋ 添加提醒',exact:true}).click();
  await poll();await expect(price()).toHaveCount(2);
  await page.getByRole('button',{name:'删除提醒',exact:true}).last().click();
  await poll();await expect(price()).toHaveCount(1);await expect(price()).toHaveValue('12.34');
  const current=await get('alerts');
  await post('alerts/rules',{expected_version:current.rules_version,rules:current.rules.map(r=>({...r,threshold:'13'}))});
  await poll();
  await expect(page.getByRole('alert').filter({hasText:'其他页面已修改提醒规则'})).toBeVisible();
  await page.getByRole('button',{name:'保存提醒规则',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'本次修改尚未保存'})).toBeVisible();
  await expect(price()).toHaveValue('12.34');expect((await get('alerts')).rules[0].threshold).toBe('13');
  await page.screenshot({path:path.join(out,'f05-conflict-desktop.png'),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2)).toBeFalsy();
  await page.screenshot({path:path.join(out,'f05-conflict-mobile.png'),fullPage:true});
  await page.setViewportSize({width:1440,height:1050});
  await page.getByRole('button',{name:'重新读取已保存规则（放弃未保存修改）',exact:true}).click();
  await expect(price()).toHaveValue('13');await price().fill('14');
  await page.route('**/api/alerts/rules',route=>route.fulfill({status:400,contentType:'application/json',body:JSON.stringify({detail:'合成保存失败'})}));
  await page.getByRole('button',{name:'保存提醒规则',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'合成保存失败'})).toBeVisible();
  await expect(price()).toHaveValue('14');await poll();await expect(price()).toHaveValue('14');
  await page.unroute('**/api/alerts/rules');
  await page.getByRole('button',{name:'保存提醒规则',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'提醒规则已保存'})).toBeVisible();
  await poll();await expect(price()).toHaveValue('14');
  results.F04_alerts='stale save rejected; newer server rule preserved';
  results.F05='edit/add/delete survive polls; failure preserves draft; reload and save succeed';

  await nav(/持仓策略/);
  const strategy=page.getByLabel('000001主要策略',{exact:true});
  await expect(strategy).toHaveValue('pending');await strategy.selectOption('swing');
  const plans=await get('holding-strategies');plans[0].strategy='exit';
  await post('holding-strategies',{plans});
  await page.getByRole('button',{name:'保存持仓策略',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'持仓策略已更新'})).toBeVisible();
  await expect(strategy).toHaveValue('swing');expect((await get('holding-strategies'))[0].strategy).toBe('exit');
  results.F04_strategy='stale strategy rejected; draft and newer server strategy preserved';

  await nav(/持仓与资金/);
  const cash=page.getByLabel('可用资金（元）',{exact:true});
  await expect(cash).toHaveValue('10000');await cash.fill('9500');
  const latest=await get('funds-estimate');
  await post('funds-estimate',{amount:'1000',expected_cash_version:latest.current_cash_version,
   expected_transaction_version:latest.current_transaction_version,expected_fund_execution_version:latest.current_fund_execution_version});
  await page.getByRole('button',{name:'保存并确认可用资金',exact:true}).click();
  await expect(page.getByRole('status').filter({hasText:'资金或账户状态已更新'})).toBeVisible();
  await expect(cash).toHaveValue('9500');expect((await get('funds-estimate')).amount).toBe('1000');
  results.F01='stale cash rejected; draft and newer confirmation preserved';

  await nav(/判断跟踪/);
  const record=page.locator('.thesis-record');
  await record.getByRole('button',{name:'继续等待',exact:true}).click();
  await expect(record.getByText('本次核对持仓数量：100',{exact:true})).toBeVisible();
  const buy=async()=>{
   const preview=await post('transactions/preview',{date:'2026-11-04',market:'SZ',kind:'stock',code:'000001',action:'buy',quantity:'100',amount:'1000',fee:'0',tax:'0'});
   await post('transactions/confirm',{token:preview.token});
  };
  await buy();await record.getByRole('button',{name:'确认复查',exact:true}).click();
  await expect(record.getByRole('alert').filter({hasText:'持仓数量已变化'})).toBeVisible();
  expect((await get('thesis-reviews')).tracks[0].reviews).toHaveLength(0);
  await record.getByRole('button',{name:'取消',exact:true}).click();
  await page.getByRole('button',{name:'刷新记录',exact:true}).click();
  await record.getByRole('button',{name:'调整判断或记录更多',exact:true}).click();
  await expect(record.getByText('本次核对持仓数量：200',{exact:true})).toBeVisible();
  await record.getByLabel('引用已有记录').selectOption('');
  await record.getByLabel('核对到的事实或证据缺口').fill('核对表单打开时的持仓');
  await record.getByLabel('复查理由').fill('继续观察');
  await record.getByLabel('下次复查日期').fill('2026-11-11');
  await buy();await record.getByRole('button',{name:'保存本次复查',exact:true}).click();
  await expect(record.getByRole('alert').filter({hasText:'持仓数量已变化'})).toBeVisible();
  await expect(record.getByLabel('复查理由')).toHaveValue('继续观察');
  expect((await get('thesis-reviews')).tracks[0].reviews).toHaveLength(0);
  await page.screenshot({path:path.join(out,'f02-holding-conflict.png'),fullPage:true});
  results.F02='quick and full stale review rejected atomically; user input preserved';
  expect(errors).toEqual([]);results.pageErrors=errors;
  fs.writeFileSync(path.join(out,'f01-f08-browser.json'),JSON.stringify(results,null,2));
  console.log(JSON.stringify(results));
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
