"""Bounded, isolated model calls over one immutable evidence snapshot."""
import asyncio
import copy
import hashlib
import json
from research_sources import model_evidence,now
from assessments import instruction as assessment_instruction,parse as parse_assessment,render as render_assessment
from model_errors import AnalysisRequestError
from evidence_checks import check
from decision_framework import for_analysis
from investment import key
from portfolio_review import for_security

def compact(value):return json.dumps(value,ensure_ascii=False,separators=(',',':'))

def stable(value):
    """Ignore acquisition metadata only; preserve dates and facts."""
    if isinstance(value,list):return [stable(x) for x in value]
    if isinstance(value,dict):return {k:stable(v) for k,v in value.items() if k not in ('captured_at','retrieved_at','cache_hit','retry_of')}
    return value

async def analyze(evidence,config,system,task,request,persist,reusable=None):
    from capital_flows import INSTRUCTION
    system+=' '+INSTRUCTION
    evidence['consistency_checks']=check(evidence)
    system+=' daily_recap只在当日复盘任务中提供；手动分析缺少该字段是正常情况，不是昨日记录缺失。昨日依据查看daily_basis，区分已有复盘和历史事实档案。数据限制只列影响当前建议的事项，用普通中文说明影响；不要向用户展示内部字段名或把所有未接入能力重复列为待办。'
    system+=' decision_framework为程序整理的带日期指标，不是新的独立事实。直接股票仓位不等于总权益风险，历史披露情景和未知穿透不能当实时精确仓位。基金按用途比较指数、费用和同区间表现，说明选择高费率基金的理由；净值已反映基金费用，不能重复扣费。长期、波段和短期分别使用质量估值、量价强弱、催化流动性，不用统一分数决定买卖。'
    system+=' 先看portfolio_review的资金和集中度约束，再用单标的证据评估。上限用于约束，配置目标需要独立依据。daily_recap.tracked_theses中的原判断和用户记录用于复查，区分条件已到期、经证据核实触发、仍缺证据；仅有价格变化不能推断投资逻辑失效。'
    assets=evidence.get('assets',[])
    boundary=evidence.get('portfolio_review') or {}
    snapshot={k:v for k,v in evidence.items() if k not in ('analysis_pipeline','retry_of','review_facts')}
    state=dict(version=1,status='running',snapshot_sha256=hashlib.sha256(compact(snapshot).encode()).hexdigest(),
        started_at=now(),stages=[],max_parallel_assets=2,
        notes='本次固定证据独立分析，不继承无限聊天历史；子任务结果是待核验模型判断。最多两个标的同时分析。')
    evidence['analysis_pipeline']=state
    def save():persist(evidence)
    async def call(identifier,label,payload,instruction,asset=None):
        digest=hashlib.sha256(compact(stable([system,instruction,payload,config.get('base_url'),config.get('model')])).encode()).hexdigest()
        stage=dict(id=identifier,label=label,status='running',started_at=now(),input_sha256=digest)
        state['stages'].append(stage);save()
        try:
            cached=next((s for s in (reusable or []) if s.get('id')==identifier and s.get('input_sha256')==digest and s.get('status')=='completed' and (asset is None or s.get('assessment'))),None)
            if cached and identifier!='portfolio':
                stage.update(copy.deepcopy(cached),reused=True,reused_at=now());return stage
            for attempt in range(2):
                stage['attempts']=attempt+1
                try:
                    result,model=await request(config,[dict(role='system',content=system),
                        dict(role='user',content=instruction+'\n\n'+compact(payload))])
                    break
                except AnalysisRequestError as exc:
                    if not exc.retryable or attempt:raise
                    stage.update(retry_reason=str(exc),retrying=True);save()
                    await asyncio.sleep(3)
                    stage['retrying']=False
            if not isinstance(result,str) or not result.strip():raise ValueError('empty result')
            stage.update(status='completed',result=result,actual_model=model,finished_at=now())
            if asset:
                stage['asset']={k:asset.get(k) for k in ('market','kind','code','name','quantity','total_cost')}
                try:
                    stage['assessment']=parse_assessment(result,asset)
                    stage['result']=render_assessment(stage['assessment'])
                except Exception:stage['assessment_error']='模型未返回有效结构化评估；保留报告，但不能采纳为策略或提醒'
            return stage
        except asyncio.CancelledError:
            stage.update(status='cancelled',finished_at=now());raise
        except Exception as exc:
            stage.update(status='failed',retrying=False,error=str(exc) if isinstance(exc,AnalysisRequestError) else '本阶段模型调用失败；未生成结论',finished_at=now())
            return stage
        finally:save()
    try:
        memory=snapshot.get('analysis_memory',{})
        if memory.get('mode')=='quick':
            current=[{k:v for k,v in a.items() if k not in ('research','daily_history')} for a in assets]
            for item,original in zip(current,assets):
                item['research']={k:v for k,v in original.get('research',{}).items() if k in ('capital_flow','industry_capital_flow','valuation','valuation_history','peer_valuation','industry_history','financial_trends','fund_allocation','fund_performance')}
            payload=model_evidence(dict(captured_at=snapshot['captured_at'],assets=current,
                available_funds=snapshot.get('available_funds'),valuation_summary=snapshot.get('valuation_summary'),
                benchmarks=snapshot.get('benchmarks'),fund_overlap=snapshot.get('fund_overlap'),
                market_context=snapshot.get('market_context'),research_coverage=snapshot.get('research_coverage'),
                daily_basis=snapshot.get('daily_basis'),analysis_memory=memory,limitations=snapshot.get('limitations')))
            if snapshot.get('scope')=='portfolio':payload['operation_context']=snapshot.get('operation_context')
            payload['decision_framework']=for_analysis(snapshot.get('decision_framework',{}),'|'.join(str(assets[0].get(k,'')) for k in ('market','kind','code')) if len(assets)==1 else None)
            payload['portfolio_review']=for_security(boundary,key(assets[0])) if len(assets)==1 else boundary
            prompt=task+'这是日内快速更新。已有评估是此前模型判断，不能当作事实或照抄结论。结合最新行情检查支持、风险、观察与失效条件；说明相对上次研究的变化和未核实事项。研究资料仅在缓存检查间隔内未变，不代表没有新事件。若行情异常或缺少证据，明确要求进一步核查，不据旧结论保证当前建议。'
            asset=assets[0] if len(assets)==1 else None
            if asset:prompt+=assessment_instruction(asset)
            stage=await call('security' if asset else 'portfolio','日内建议更新',payload,prompt,asset)
            if stage['status']!='completed':raise ValueError('quick update failed')
            state.update(status='partial' if stage.get('assessment_error') else 'completed',finished_at=now());save()
            return stage['result'],stage['actual_model']
        if len(assets)<=1:
            single={**snapshot,'decision_framework':for_analysis(snapshot.get('decision_framework',{}),'|'.join(str(assets[0].get(k,'')) for k in ('market','kind','code')))}
            if snapshot.get('scope')!='portfolio':single.pop('operation_context',None)
            single['portfolio_review']=for_security(boundary,key(assets[0]))
            stage=await call('security','单标的独立分析',model_evidence(single),task+
                '只分析当前标的，引用来源日期与链接。'+assessment_instruction(assets[0]),assets[0])
            if stage['status']!='completed':raise ValueError('single failed')
            state.update(status='partial' if stage.get('assessment_error') else 'completed',finished_at=now());save()
            return stage['result'],stage['actual_model']
        market=await call('market','市场环境摘要',model_evidence(dict(captured_at=snapshot['captured_at'],
            benchmarks=snapshot.get('benchmarks',{}),market_context={k:v for k,v in snapshot.get('market_context',{}).items() if k!='fund_comparisons'})),
            '仅分析市场环境，不评价个股或用户仓位。输出趋势、行业环境、重要事件、数据缺口。每项注明日期、来源，限1200字。')
        def excerpt(stage):
            text=stage.get('result','')
            return {**{k:stage[k] for k in ('id','label','status')},'result':text[:8000],
                'truncated':len(text)>8000,'error':stage.get('error'),
                'research_reused':stage.get('research_reused',False),'source_record_id':stage.get('source_record_id'),
                'research_captured_at':stage.get('research_captured_at'),'finished_at':stage.get('finished_at')}
        sem=asyncio.Semaphore(2)
        async def asset_job(index,asset):
            async with sem:
                identity=f"{asset.get('market')}:{asset['code']}"
                archive=next((a for a in memory.get('assessments',[]) if a.get('key')=='|'.join(str(asset.get(k,'')) for k in ('market','kind','code'))),None)
                if archive and memory.get('mode')=='incremental':
                    stage=dict(id='asset:'+identity,label=asset['name']+' '+asset['code'],status='completed',
                        asset=copy.deepcopy(archive['asset']),assessment=copy.deepcopy(archive['assessment']),
                        result=archive.get('result') or render_assessment(archive['assessment']),actual_model=archive['actual_model'],
                        finished_at=archive.get('finished_at'),research_reused=True,source_record_id=archive['record_id'],
                        source_stage_id=archive.get('stage_id'),research_captured_at=archive['captured_at'])
                    state['stages'].append(stage);save();return stage
                data=copy.deepcopy(asset)
                # Stable evidence ids address the saved snapshot, never model inventions.
                for name,source in data.get('research',{}).items():
                    source['evidence_id']=identity+':'+name
                payload=model_evidence(dict(captured_at=snapshot['captured_at'],assets=[data],market_summary=excerpt(market),
                    portfolio_review=for_security(boundary,key(asset)),
                    decision_framework=for_analysis(snapshot.get('decision_framework',{}),'|'.join(str(asset.get(k,'')) for k in ('market','kind','code'))),
                    previous_assessment=archive,
                    daily_basis={**{k:v for k,v in snapshot.get('daily_basis',{}).items() if k not in ('assets','report')},'assets':[a for a in snapshot.get('daily_basis',{}).get('assets',[]) if a.get('key')=='|'.join(str(asset.get(k,'')) for k in ('market','kind','code'))]},
                    holdings_context=snapshot.get('holdings_context'),limitations=snapshot.get('limitations',[])))
                return await call('asset:'+identity,asset['name']+' '+asset['code'],payload,
                    '独立研究这一个标的，不猜测其他持仓。市场摘要是模型判断，不是原始事实。'
                    '按【当前用户计划】【建议策略/基金用途】【支持证据】【反对证据及风险】【观察条件】【失效条件】【缺项】输出，限1800字。'
                    '事实引用evidence_id、来源日期与链接；建议与用户计划明确分开，不自动修改。基金不用股票长短波段分类。'+assessment_instruction(asset),asset)
        order={row['key']:i for i,row in enumerate(boundary.get('priorities',[]))}
        ordered=sorted(assets,key=lambda asset:order.get(key(asset),len(order)))
        jobs=[asyncio.create_task(asset_job(i,a)) for i,a in enumerate(ordered)]
        try:reports=await asyncio.gather(*jobs)
        finally:
            for job in jobs:
                if not job.done():job.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)
        if not any(r['status']=='completed' for r in reports):raise ValueError('all assets failed')
        # Re-read bounded original risk/financial evidence, not just generated summaries.
        checks=[]
        for asset in assets:
            data={k:v for k,v in asset.items() if k!='research'}
            data['research']={k:v for k,v in asset.get('research',{}).items() if k in (
                'announcement_pdfs','financial_trends','fund_allocation','fund_performance',
                'valuation','valuation_history','peer_valuation','capital_flow','industry_capital_flow','fund_profile','fund_rules','fund_holdings')}
            if 'fund_history' in asset.get('research',{}):data['research']['fund_history']=asset['research']['fund_history']
            checks.append(data)
        payload=model_evidence(dict(captured_at=snapshot['captured_at'],assets=checks,
            valuation_summary=snapshot.get('valuation_summary'),available_funds=snapshot.get('available_funds'),
            fund_overlap=snapshot.get('fund_overlap'),fund_comparisons=snapshot.get('market_context',{}).get('fund_comparisons'),
            daily_recap=snapshot.get('daily_recap'),research_coverage=snapshot.get('research_coverage')))
        payload['benchmarks']=model_evidence(snapshot.get('benchmarks',{}))
        payload['market_context']=model_evidence({k:v for k,v in snapshot.get('market_context',{}).items() if k!='fund_comparisons'})
        payload['daily_basis']=snapshot.get('daily_basis')
        payload['operation_context']=snapshot.get('operation_context')
        payload['decision_framework']=for_analysis(snapshot.get('decision_framework',{}))
        payload['portfolio_review']=boundary
        payload['research_reuse']=memory
        payload['consistency_checks']=snapshot.get('consistency_checks')
        payload['market_summary']=excerpt(market);payload['security_reports']=[excerpt(r) for r in reports]
        final=await call('portfolio','组合汇总与交叉核对',payload,task+
            '这是分层流程最后一步。先检查子报告与原始关键证据的冲突，子报告不是事实来源，不把一致意见当独立证据。'
            '核对在内部完成，报告先给用户组合结论和可选行动，不以“先核对子报告”等内部流程开头。'
            '确有冲突时说明已采用哪个口径及理由；仅把影响决策且仍未解决的事项列入数据限制，不让用户补交系统已提供的指标。'
            '基金比较可能排除收益不可用基金，缺席不代表身份错配；按明确代码核对，不按列表位置推断。'
            '若有daily_recap，报告按今日变化、昨日判断验证、下一交易日观察条件组织；只简述未变化事项，不重复罗列所有历史指标。'
            '逐标的说明原判断、当前证据、维持或调整及理由；观察条件区分已触发、未触发、证据不足、需用户决定。'
            '不编造具体阈值或期限；缺少依据时说明需要哪项事实，风险预算由用户决定。空交易列表只代表没有录入交易，不代表账户实际没有成交。'
            '失败或截断的子任务明确列出，禁止补造其结论。以程序提供金额为准，不重复计算持仓。'
            '输出组合重点、各标的一行建议、集中与重叠风险、按优先级排序的观察待办及条件、数据缺口与日期。'
            '详细单标的报告已单独保存，无需全文复述；缺少风险偏好时不强定目标仓位。')
        if final['status']!='completed':raise ValueError('summary failed')
        partial=any(s['status']=='failed' or s.get('assessment_error') for s in state['stages'])
        state.update(status='partial' if partial else 'completed',finished_at=now());save()
        prefix='部分阶段失败，以下为不完整分析；请展开分层分析查看缺项。\n\n' if partial else ''
        return prefix+final['result'],final['actual_model']
    except asyncio.CancelledError:
        state.update(status='cancelled',finished_at=now());save();raise
    except Exception:
        state.update(status='failed',finished_at=now());save();raise
