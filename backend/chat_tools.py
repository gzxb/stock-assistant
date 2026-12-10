"""Explicit versioned tool contracts; models never supply routes or SQL."""
import inspect
import json
import re
from dataclasses import dataclass
from investment import key


@dataclass(frozen=True)
class Tool:
    name: str
    permission: str
    description: str
    fields: tuple = ()
    version: int = 1
    timeout: int = 45


TOOLS = {t.name:t for t in (
    Tool('portfolio','read','读取持仓、确认资金、策略和当前约束',('key',)),
    Tool('history','read','读取分析、昨日复盘和方案；referenced_plans标明本轮可引用方案及下一步。仅next_action=refresh_plan时刷新，否则用plan重新生成。',('key',)),
    Tool('transactions','read','只读已录入成交、分红、费用与资金变动，支持日期过滤和分页；不得修改账本',('key','start_date','end_date','offset','limit')),
    Tool('report','read','读取用户明确选中的报告或方案；方案基金明细可用offset和limit分页，遗漏时缩小limit继续查。只授予读取，不授予重试、采纳或反馈权限',('task_id','offset','limit')),
    Tool('alerts','read','读取提醒和待办',('key',)),
    Tool('quote','compute','刷新指定证券行情，不调用模型',('key',)),
    Tool('calculate','compute','以本轮verified_facts引用做Decimal计算。先查询资料，下一轮用operands事实ID数组；sum合计预计支出，difference第一项减第二项同口径金额，budget可用资金减预计支出并返回剩余/缺口；不接受自填数值。',('operation','operands')),
    Tool('candidates','read','读取已核验候选及筛选日期',()),
    Tool('analyze','compute','将调用已选择研究模型，启动已有分析任务',('key','purpose')),
    Tool('plan','compute','将调用已选择研究模型，生成操作方案、基金周安排或候选深研',('candidates',)),
    Tool('size','compute','已有方案调整数量、金额、费用和仓位的确定性试算',('plan_id','selected','quantities','budget','batches')),
    Tool('refresh_plan','compute','刷新本会话任务或本轮history引用的有效方案执行条件。禁止刷新跨日或输入变化的方案，应调用plan；不绕过原服务有效性检查。',('plan_id',)),
    Tool('task','read','读取本会话已启动任务结果',('task_id',)),
    Tool('retry_task','compute','重试本会话已有失败分析或方案',('task_id',)),
    Tool('strategy','write','确认后修改证券策略、退出偏好或基金用途',('key','strategy','exit_plan','note')),
    Tool('alert','write','确认后创建、修改或关闭价格提醒',('key','rule_id','direction','threshold','enabled')),
    Tool('watch','write','确认后标记待办',('id','done')),
    Tool('adopt','write','确认后采纳已验证研究建议',('key','record_id')),
    Tool('feedback','write','确认后记录方案执行反馈，不添加成交',('key','plan_id','state','record_id')),
    Tool('fund_execution','write','确认后更新基金本周已投金额',('key','amount')),
    Tool('remember','write','确认后保存用户明确表达的偏好、决策或待跟进；security_key可限定适用证券，topic为用户明确表达的偏好主题，冲突由用户选择',('kind','text','source_message_id','scope','security_key','topic')),
)}


def allowed_in_mode(name,mode):
    if mode in ('auto','research'):return True
    if mode=='explain':return TOOLS[name].permission=='read' or name=='calculate'
    return TOOLS[name].permission=='read' or name in ('quote','size','refresh_plan','calculate')


def arguments_schema(tool):
    properties={}
    for field in tool.fields:
        if field in ('enabled','done'):schema=dict(type='boolean')
        elif field in ('selected','candidates','operands'):schema=dict(type='array',items=dict(type='string'),maxItems=12 if field=='operands' else 500)
        elif field=='quantities':schema=dict(type='object',additionalProperties=dict(type='string'))
        elif field in ('batches','offset','limit'):schema=dict(type='integer',minimum=0 if field=='offset' else 1)
        else:schema=dict(type='string')
        if field=='scope':schema.update(enum=['global','session'],description='默认global供全部会话使用；仅本次讨论用session。最终范围由用户确认。')
        if field=='key':schema.update(description='证券唯一身份，格式为市场|类型|六位代码，例如SZ|stock|000001；组合查询请省略，不可填写证券名称、代码简称或null')
        if field=='operation':schema.update(enum=['sum','difference','budget'])
        properties[field]=schema
    required={'calculate':['operation','operands'],'quote':['key'],'task':['task_id'],'report':['task_id'],'retry_task':['task_id'],'size':['plan_id','selected'],
        'refresh_plan':['plan_id'],'watch':['id','done'],'adopt':['key','record_id'],
        'feedback':['key','plan_id','state'],'fund_execution':['key','amount'],
        'remember':['kind','text','source_message_id'],'alert':['key'],'strategy':['key']}.get(tool.name,[])
    return dict(type='object',properties=properties,required=required,additionalProperties=False)


def validate_call(call, session, assets):
    if not isinstance(call,dict) or set(call)-{'tool','arguments'}:
        raise ValueError('工具调用结构无效')
    if not isinstance(call.get('tool'),str):raise ValueError('工具名称必须为字符串')
    tool=TOOLS.get(call.get('tool'))
    if not tool:raise ValueError('未知工具')
    args=call.get('arguments',{})
    if not isinstance(args,dict) or set(args)-set(tool.fields):raise ValueError('工具参数无效')
    required=set(arguments_schema(tool)['required'])
    if session['kind']=='security':required.discard('key')
    # Null optional parameters carry no information; omit rather than reject.
    args={k:v for k,v in args.items() if v is not None or k in required}
    if isinstance(args.get('quantities'),dict):args['quantities']={k:v for k,v in args['quantities'].items() if v is not None}
    missing=required-set(args)
    if missing:raise ValueError('工具缺少必填参数：'+','.join(sorted(missing)))
    for field,value in args.items():
        if field in ('enabled','done'):
            if type(value) is not bool:raise ValueError('工具开关必须为布尔值：'+field)
        elif field in ('selected','candidates','operands'):
            if not isinstance(value,list) or len(value)>500 or any(not isinstance(v,str) for v in value):raise ValueError('工具列表参数无效：'+field)
        elif field=='quantities':
            if not isinstance(value,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in value.items()):raise ValueError('股数映射须使用字符串值')
        elif field in ('batches','offset','limit'):
            if type(value) is not int or value<(0 if field=='offset' else 1):raise ValueError('整数参数无效：'+field)
            if field=='limit' and value>50:raise ValueError('每页最多50条交易')
        elif not isinstance(value,str):raise ValueError('工具参数须使用字符串，未用字段请省略：'+field)
    if len(json.dumps(args,ensure_ascii=False))>5000:raise ValueError('工具参数过长')
    if session['kind']=='temporary' and tool.name not in ('remember',):
        raise ValueError('临时问答不读取账户，请新建组合或证券会话')
    target=args.get('key')
    if target is not None:
        if not isinstance(target,str) or not re.fullmatch(r'(SH|SZ|BJ|OTC)\|(stock|etf|fund)\|\d{6}',target):
            raise ValueError('证券身份无效')
        if target not in {key(a) for a in assets}:raise ValueError('证券不在当前持仓中')
    if session['kind']=='security':
        if target and target!=session['security_key']:raise ValueError('拒绝跨证券调用')
        if tool.name in ('portfolio','history','transactions','alerts','quote','analyze','strategy','alert','adopt','feedback','fund_execution'):
            args={**args,'key':session['security_key']}
        if tool.name in ('plan','size','refresh_plan','candidates') or args.get('purpose')=='recap':raise ValueError('组合任务请进入组合会话')
    if tool.name in ('quote','strategy','alert','adopt','feedback','fund_execution') and not args.get('key'):
        raise ValueError('请指定证券')
    return tool,args


class ServiceAdapter:
    """Only callers holding an explicit fixed path can invoke an existing service."""
    def __init__(self,app):self.app=app

    async def call(self,path,body=None,**params):
        method='GET' if body is None else 'POST'
        route=next((r for r in self.app.routes if getattr(r,'path',None)==path and method in getattr(r,'methods',())),None)
        if route is None:raise ValueError('服务入口不可用')
        class Payload:
            async def json(self):return body
        kwargs=dict(params)
        if 'request' in inspect.signature(route.endpoint).parameters:kwargs['request']=Payload()
        result=route.endpoint(**kwargs)
        return await result if inspect.isawaitable(result) else result
