/* Synthetic fixture only: paged audit history, mode limits and numeric rendering. */
const {chromium}=require('@playwright/test');
const fs=require('node:fs');const path=require('node:path');
(async()=>{
  const base=process.env.CHAT_TEST_URL||'http://127.0.0.1:18773';
  const output=path.resolve(__dirname,'../runtime-ui-test/v12-optimization');fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--no-proxy-server']});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];const calls=[];
    page.on('pageerror',e=>errors.push(String(e)));page.on('request',r=>{if(r.url().includes('/api/chat/'))calls.push(r.url())});
    if((await(await page.request.get(base+'/api/model')).json()).model!=='offline-mock')throw Error('Synthetic fixture required');
    const headers={'X-Stock-Client':'local-ui'};
    const seeded=await page.request.post(base+'/api/test/long-chat',{headers,data:{}});if(!seeded.ok())throw Error(await seeded.text());
    const session=await seeded.json();
    await page.goto(base);await page.evaluate(id=>localStorage.setItem('stock-chat-id',id),session.id);await page.reload();
    await page.getByRole('button',{name:'对话助手'}).click();
    await page.getByRole('heading',{name:'长会话验收',exact:true}).waitFor();
    await page.getByText('历史问题 44',{exact:true}).waitFor();
    if(await page.locator('.chat-turn').count()!==12)throw Error('Initial history must be bounded to 12 turns');
    await page.getByLabel('继续提问',{exact:true}).fill('今天需要核对什么？');
    await page.getByRole('button',{name:'发送',exact:true}).click();
    await page.getByRole('heading',{name:'当前先核对持仓与复查条件',exact:true}).waitFor();
    await page.getByRole('button',{name:'发送',exact:true}).waitFor();
    if(await page.locator('.chat-turn').count()!==12)throw Error('A new turn expanded the default history window');
    for(let i=0;i<3;i++)await page.getByRole('button',{name:'加载更早对话与依据',exact:true}).click();
    await page.getByText('历史问题 0',{exact:true}).waitFor();
    if(await page.locator('.chat-turn').count()!==46)throw Error('History pages duplicated or omitted a turn');
    const earliest=page.locator('.chat-turn').first();await earliest.locator('.chat-run > summary').click();
    await earliest.locator('.chat-tool > summary').click();await earliest.getByText('历史依据 0',{exact:true}).waitFor();
    const jump=await page.getByRole('button',{name:'回到最新消息',exact:false}).boundingBox(),composer=await page.locator('.chat-composer').boundingBox();
    if(!jump||!composer||jump.y+jump.height>composer.y)throw Error('Jump-to-latest overlaps composer');
    await page.screenshot({path:path.join(output,'long-history-desktop.png'),fullPage:true});
    // One outstanding poll may deliver the just-completed turn's final state.
    const settling=calls.filter(u=>u.includes('/timeline')).length;
    await page.waitForTimeout(3600);
    if(calls.filter(u=>u.includes('/timeline')).length-settling>1)throw Error('Idle polling repeatedly reloaded the transcript');
    const before=calls.filter(u=>u.includes('/timeline')).length;
    await page.waitForTimeout(3600);
    if(calls.filter(u=>u.includes('/timeline')).length!==before)throw Error('Idle polling reloaded the transcript');
    if(calls.some(u=>/\/sessions\/[^/?]+$/.test(u)))throw Error('UI loaded the unbounded legacy detail endpoint');
    await page.getByRole('button',{name:'回到最新消息',exact:false}).click();
    async function send(text,mode){await page.getByLabel('处理方式',{exact:true}).selectOption(mode);await page.getByLabel('继续提问',{exact:true}).fill(text);await page.getByRole('button',{name:'发送',exact:true}).click();await page.getByRole('button',{name:'发送',exact:true}).waitFor()}
    await send('核验数值','explain');
    await page.getByRole('heading',{name:'持仓数量已核对',exact:true}).waitFor();
    await page.getByText(/当前持仓为8 只（持仓总数/).waitFor();
    await page.locator('.chat-verified > summary').click();await page.locator('.chat-verified').getByText(/来源：/).waitFor();
    const detail=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
    if(detail.runs[0].budget.research!==0)throw Error('Explain unexpectedly launched paid research');
    await send('刷新行情','refresh');
    await page.getByRole('heading',{name:'当前先核对持仓与复查条件',exact:true}).last().waitFor();
    const refreshed=await(await page.request.get(base+'/api/chat/sessions/'+session.id)).json();
    if(refreshed.runs[0].tools[0].tool_name!=='quote'||refreshed.runs[0].budget.research!==0)throw Error('Refresh must query quotes without research');
    await page.getByLabel('处理方式',{exact:true}).selectOption('research');
    await page.getByText('允许使用所选研究模型，可能产生额外费用；有效研究优先复用。对话回答使用对话模型。',{exact:true}).waitFor();
    await page.screenshot({path:path.join(output,'modes-desktop.png'),fullPage:true});
    await page.setViewportSize({width:390,height:844});
    await page.locator('.chat-transcript').evaluate(el=>el.scrollTop=el.scrollHeight);
    const box=await page.locator('.chat-input-box').boundingBox();if(!box||box.y+box.height>844)throw Error('Mobile composer hidden');
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))throw Error('Mobile overflow');
    await page.screenshot({path:path.join(output,'modes-mobile.png'),fullPage:true});
    if(errors.length)throw Error(errors.join('\n'));
    fs.writeFileSync(path.join(output,'browser-result.json'),JSON.stringify({passed:true,checks:['12-turn initial page and bounded followups','46 turns without duplicates','old tool evidence accessible','idle transcript unchanged','no legacy full-history request','verified numeric facts with source','explain mode without research','quote refresh without research','research cost notice','desktop and mobile'],pageErrors:errors},null,2));
    console.log('Optimization browser acceptance passed');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
