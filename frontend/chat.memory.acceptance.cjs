/* Synthetic local fixture only; never reads or mutates a real account. */
const {chromium}=require('@playwright/test');
const fs=require('node:fs');
const path=require('node:path');
(async()=>{
  const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773';
  const output=path.resolve(__dirname,'../runtime-ui-test/global-memory');
  fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch({headless:true,channel:'msedge',args:['--no-proxy-server']});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1050}});
    const errors=[];page.on('pageerror',e=>errors.push(String(e)));
    if((await (await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Fixture required');
    const headers={'X-Stock-Client':'local-ui'};
    async function post(route,data){const r=await page.request.post(base+'/api/chat/'+route,{headers,data});if(!r.ok())throw Error(await r.text());return r.json()}
    const prior=await (await page.request.get(base+'/api/chat/sessions')).json();
    for(const s of prior){
      const detail=await (await page.request.get(base+'/api/chat/sessions/'+s.id)).json();
      for(const m of detail.memories.filter(m=>m.scope==='global'))await post('sessions/'+s.id+'/memories/'+m.id,{delete:true});
      await post('sessions/'+s.id+'/delete',{delete_memories:true});
    }
    const a=await post('sessions',{kind:'temporary',title:'记忆来源会话'});
    const b=await post('sessions',{kind:'temporary',title:'另一个会话'});
    async function open(s){await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),s.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();await page.getByRole('heading',{name:s.title,exact:true}).waitFor();await page.getByLabel('会话设置与记忆').click();await page.locator('.chat-memories > summary').click()}
    await open(a);
    if(await page.getByLabel('新增记忆范围',{exact:true}).inputValue()!=='global')throw Error('Global must be default');
    await page.getByLabel('新增记忆',{exact:true}).fill('偏向长期持有，减少频繁操作');
    await page.getByRole('button',{name:'确认添加记忆',exact:true}).click();
    const scopeLabel='记忆范围：偏向长期持有，减少频繁操作';
    await page.getByLabel(scopeLabel,{exact:true}).waitFor();
    await page.screenshot({path:path.join(output,'memory-desktop.png'),fullPage:true});
    await open(b);
    await page.getByLabel(scopeLabel,{exact:true}).waitFor();
    await page.getByLabel(scopeLabel,{exact:true}).selectOption('session');
    await page.waitForFunction(()=>document.querySelector('select[aria-label="记忆范围：偏向长期持有，减少频繁操作"]')?.value==='session');
    await open(a);
    if(await page.getByLabel(scopeLabel,{exact:true}).count())throw Error('Session memory leaked');
    await open(b);
    await page.getByLabel(scopeLabel,{exact:true}).selectOption('global');
    await page.waitForFunction(()=>document.querySelector('select[aria-label="记忆范围：偏向长期持有，减少频繁操作"]')?.value==='global');
    await post('sessions/'+a.id+'/delete',{});
    await open(b);
    await page.getByLabel(scopeLabel,{exact:true}).waitFor();
    page.once('dialog',d=>d.accept('更新后的长期偏好'));
    await page.locator('.chat-tool').filter({has:page.getByLabel(scopeLabel,{exact:true})}).getByRole('button',{name:'修改',exact:true}).click();
    const edited=page.getByLabel('记忆范围：更新后的长期偏好',{exact:true});await edited.waitFor();
    await page.setViewportSize({width:390,height:844});
    await page.getByLabel('新增记忆',{exact:true}).scrollIntoViewIfNeeded();
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
    await page.screenshot({path:path.join(output,'memory-mobile.png'),fullPage:true});
    const row=page.locator('.chat-tool').filter({has:edited});
    await row.getByRole('button',{name:'停用',exact:true}).click();
    await row.getByText('已停用或失效',{exact:true}).waitFor();
    await row.getByRole('button',{name:'删除',exact:true}).click();
    await edited.waitFor({state:'detached'});
    await page.getByRole('button',{name:'完成',exact:true}).click();
    await page.getByLabel('继续提问',{exact:true}).fill('请记住：保留底仓');
    await page.getByRole('button',{name:'发送',exact:true}).click();
    const choice=page.getByLabel('保存记忆范围',{exact:true});await choice.waitFor();
    if(await choice.inputValue()!=='global')throw Error('New confirmation should default global');
    await choice.selectOption('session');
    await page.getByRole('button',{name:'确认变更',exact:true}).click();
    await page.getByRole('heading',{name:'保存记忆 · 已执行',includeHidden:true}).waitFor({state:'attached'});
    const detail=await (await page.request.get(base+'/api/chat/sessions/'+b.id)).json();
    if(detail.memories.length!==1||detail.memories[0].scope!=='session')throw Error('User-selected scope was not saved');
    await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
    await page.getByLabel('会话设置与记忆').click();await page.locator('.chat-memories > summary').click();
    await page.getByLabel('记忆范围：保留底仓',{exact:true}).waitFor();
    if(errors.length)throw Error(errors.join('\n'));
    fs.writeFileSync(path.join(output,'browser-result.json'),JSON.stringify({passed:true,checks:['global default','manual add','cross-session sharing','scope conversion and isolation','source chat deletion survival','edit','disable','delete','confirmation scope override','reload persistence','desktop and mobile'],pageErrors:errors},null,2));
    console.log('Memory browser acceptance passed');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
