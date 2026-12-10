/* Batch 2 browser verification against offline-mock synthetic fixture only. */
const {chromium}=require('@playwright/test');const fs=require('node:fs');const path=require('node:path');
(async()=>{
 const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773',out=path.resolve(__dirname,'../runtime-ui-test/v12-batch2');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(String(e)));
  if((await(await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Synthetic fixture required');
  const headers={'X-Stock-Client':'local-ui'};
  const prior=await(await page.request.get(base+'/api/chat/sessions')).json();
  for(const old of prior){
   const d=await(await page.request.get(base+'/api/chat/sessions/'+old.id)).json();
   for(const m of d.memories.filter(m=>m.scope==='global'))await page.request.post(base+'/api/chat/sessions/'+old.id+'/memories/'+m.id,{headers,data:{delete:true}});
   await page.request.post(base+'/api/chat/sessions/'+old.id+'/delete',{headers,data:{delete_memories:true}});
  }
  const session=await(await page.request.post(base+'/api/chat/sessions',{headers,data:{kind:'portfolio',temporary:true,title:'第二批记忆验收'}})).json();
  async function open(){await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),session.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();await page.getByRole('heading',{name:session.title,exact:true}).waitFor();await page.getByLabel('会话设置与记忆').click();await page.locator('.chat-memories > summary').click()}
  await open();
  async function add(text,topic='持有策略',target='SZ|stock|000001'){
   await page.getByLabel('新增记忆',{exact:true}).fill(text);await page.getByLabel('新增记忆对象',{exact:true}).selectOption(target);
   await page.getByLabel('新增记忆主题',{exact:true}).fill(topic);await page.getByRole('button',{name:'确认添加记忆',exact:true}).click();
  }
  await add('长期保留底仓');await page.getByLabel('记忆对象：长期保留底仓',{exact:true}).waitFor();
  if(await page.getByLabel('记忆对象：长期保留底仓',{exact:true}).inputValue()!=='SZ|stock|000001')throw Error('Memory subject missing');
  await add('短期持有并频繁复查');
  const conflict=page.getByRole('region',{name:'记忆冲突处理'});
  // A section with an aria-label exposes a named region.
  await conflict.getByRole('heading',{name:'保存前核对记忆',exact:true}).waitFor();
  await conflict.locator('p').filter({hasText:'旧内容：长期保留底仓'}).waitFor();
  let detail=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
  if(detail.memories.filter(m=>m.status==='confirmed').length!==1)throw Error('Unconfirmed conflict changed memory');
  await conflict.getByRole('button',{name:'取消本次保存',exact:true}).click();
  await add('短期持有并频繁复查');await conflict.getByRole('button',{name:'同时保留',exact:true}).click();
  await page.getByLabel('记忆对象：短期持有并频繁复查',{exact:true}).waitFor();
  await add('先观察，等待资料完整');await conflict.getByRole('button',{name:'替换列出的旧项',exact:true}).click();
  await page.getByLabel('记忆对象：先观察，等待资料完整',{exact:true}).waitFor();
  detail=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
  if(detail.memories.filter(m=>m.status==='confirmed').length!==1||detail.memories.filter(m=>m.status==='invalidated').length!==2)throw Error('Replace must invalidate reviewed old memories');
  // One identical topic for another subject must not trigger a conflict.
  await add('候选证券优先短期观察','持有策略','SZ|stock|000003');
  await page.getByLabel('记忆对象：候选证券优先短期观察',{exact:true}).waitFor();
  if(await conflict.count())throw Error('Unrelated security generated a conflict');
  await add('通用的组合复查偏好','通用复查','');
  await page.getByLabel('记忆对象：通用的组合复查偏好',{exact:true}).waitFor();
  await page.screenshot({path:path.join(out,'memory-subject-desktop.png'),fullPage:true});
  await page.reload();await page.getByRole('button',{name:'对话助手'}).click();await page.getByLabel('会话设置与记忆').click();await page.locator('.chat-memories > summary').click();
  await page.getByLabel('记忆对象：先观察，等待资料完整',{exact:true}).waitFor();
  if(await page.getByLabel('记忆对象：先观察，等待资料完整',{exact:true}).inputValue()!=='SZ|stock|000001')throw Error('Subject not persistent');
  await page.setViewportSize({width:390,height:844});await add('换一个持有周期','持有策略');
  await conflict.getByRole('heading',{name:'保存前核对记忆',exact:true}).waitFor();
  const button=conflict.getByRole('button',{name:'替换列出的旧项',exact:true});await button.scrollIntoViewIfNeeded();
  const box=await button.boundingBox();if(!box||box.x<0||box.x+box.width>390||box.y+box.height>844)throw Error('Conflict choices inaccessible on mobile');
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
  await page.screenshot({path:path.join(out,'memory-conflict-mobile.png'),fullPage:true});
  await conflict.getByRole('button',{name:'取消本次保存',exact:true}).click();
  const security=await(await page.request.post(base+'/api/chat/sessions',{headers,data:{kind:'security',security_key:'SZ|stock|000001',temporary:true,title:'单证券记忆对象验收'}})).json();
  await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),security.id);await page.reload();await page.getByRole('button',{name:'对话助手'}).click();
  await page.getByRole('heading',{name:security.title,exact:true}).waitFor();await page.getByLabel('会话设置与记忆').click();await page.locator('.chat-memories > summary').click();
  if(await page.getByLabel('新增记忆对象',{exact:true}).inputValue()!=='SZ|stock|000001')throw Error('New security memory must suggest the current object');
  if(await page.getByLabel('新增记忆对象',{exact:true}).locator('option[value="SZ|stock|000003"]').count())throw Error('Security memory picker offered another subject');
  if(await page.getByLabel('记忆对象：候选证券优先短期观察',{exact:true}).inputValue()!=='SZ|stock|000003')throw Error('Other memory subject was misleadingly rendered as general');
  if(errors.length)throw Error(errors.join('\n'));
  fs.writeFileSync(path.join(out,'browser-result.json'),JSON.stringify({passed:true,checks:['explicit security subject','conflict requires choice','cancel without mutation','keep both','replace preserves invalidated records','unrelated subject isolation','general preference','reload persistence','mobile choices','security picker and existing subjects'],pageErrors:errors},null,2));
  console.log('Batch 2 browser acceptance passed');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
