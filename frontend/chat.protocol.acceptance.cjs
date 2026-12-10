/* Synthetic fixture only. No provider requests or real credentials. */
const {chromium,expect}=require('@playwright/test');const fs=require('node:fs');const path=require('node:path');
(async()=>{
 const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773',out=path.resolve(__dirname,'../runtime-ui-test/v12-batch3');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(String(e)));
  const initial=await(await page.request.get(base+'/api/model')).json();if(initial.model!=='offline-mock')throw Error('Synthetic fixture required');
  const headers={'X-Stock-Client':'local-ui'};
  async function post(route,data){const r=await page.request.post(base+'/api/'+route,{headers,data});if(!r.ok())throw Error(await r.text());return r.json()}
  await post('model',{base_url:initial.base_url,model:'offline-mock',chat_output_mode:'compatible',chat_format_fallback:false});
  await page.goto(base);await page.getByRole('button',{name:'模型设置'}).click();
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('input')).some(i=>i.value==='offline-mock'));
  await page.getByLabel('对话输出方式',{exact:true}).selectOption('json_schema');await page.getByLabel('结构化格式不支持时降级',{exact:true}).check();
  await page.getByRole('button',{name:'保存配置',exact:true}).click();await page.getByText('配置已保存',{exact:true}).waitFor();
  await page.getByLabel('配置名称',{exact:true}).fill('合成严格方案');await page.getByRole('button',{name:'保存当前配置为新方案',exact:true}).click();
  await page.getByText(/合成严格方案 · offline-mock/).waitFor();
  const profile=(await(await page.request.get(base+'/api/model-profiles')).json()).find(p=>p.label==='合成严格方案');
  if(profile.chat_output_mode!=='json_schema'||!profile.chat_format_fallback)throw Error('Profile lost protocol settings');
  await page.getByLabel('对话输出方式',{exact:true}).selectOption('json_object');await page.getByRole('button',{name:'保存配置',exact:true}).click();
  await post('model-profiles/activate',{id:profile.id});
  await page.reload();await page.getByRole('button',{name:'模型设置'}).click();
  await expect(page.getByLabel('对话输出方式',{exact:true})).toHaveValue('json_schema');
  await expect(page.getByLabel('结构化格式不支持时降级',{exact:true})).toBeChecked();
  await page.screenshot({path:path.join(out,'protocol-settings-desktop.png'),fullPage:true});
  const session=await post('chat/sessions',{kind:'portfolio',temporary:true,title:'结构化输出验收'});
  await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),session.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
  await page.getByRole('heading',{name:session.title,exact:true}).waitFor();
  async function send(text){await page.getByLabel('继续提问',{exact:true}).fill(text);await page.getByRole('button',{name:'发送',exact:true}).click();await page.getByRole('button',{name:'发送',exact:true}).waitFor()}
  await send('格式不支持时查询我的持仓');await page.getByRole('heading',{name:'当前先核对持仓与复查条件',exact:true}).waitFor();
  await page.getByText('本轮结构化格式未获服务支持，已按配置改用兼容方式；额外请求已计入额度，模型配置未更改。',{exact:true}).waitFor();
  let detail=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
  if(detail.runs[0].budget.model_calls!==4||!detail.runs[0].budget.format_fallback)throw Error('Fallback not counted');
  if((await(await page.request.get(base+'/api/model')).json()).chat_output_mode!=='json_schema')throw Error('Fallback changed saved configuration');
  await page.locator('.chat-run > summary').last().click();await page.getByText('模型请求耗时与用量',{exact:true}).click();
  await page.getByText(/严格结构 · 用量未知 · 格式不支持/).waitFor();
  await page.screenshot({path:path.join(out,'protocol-fallback-desktop.png'),fullPage:true});
  await send('模拟鉴权失败');await page.getByText(/工具规划失败：模型服务返回 HTTP 401/).waitFor();
  detail=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
  if(detail.runs[0].budget.model_calls!==1||detail.runs[0].budget.format_fallback)throw Error('Authentication failure retried');
  await page.setViewportSize({width:390,height:844});await page.getByRole('button',{name:'模型设置'}).click();
  await page.getByLabel('对话输出方式',{exact:true}).scrollIntoViewIfNeeded();
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
  await page.screenshot({path:path.join(out,'protocol-settings-mobile.png'),fullPage:true});
  await post('model',{base_url:initial.base_url,model:'offline-mock',chat_output_mode:'compatible',chat_format_fallback:false});
  await post('model-profiles/delete',{id:profile.id});
  if(errors.length)throw Error(errors.join('\n'));
  fs.writeFileSync(path.join(out,'browser-result.json'),JSON.stringify({passed:true,checks:['explicit mode settings','profile persistence and activation','strict unsupported fallback counted','saved configuration unchanged','provider failure no retry','protocol request audit','desktop and mobile'],pageErrors:errors},null,2));console.log('Protocol browser acceptance passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
