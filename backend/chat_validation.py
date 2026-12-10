"""Strict JSON protocol, bounded tool selection and evidence citations."""
import json
import re


def parse(text):
    if not isinstance(text,str) or len(text)>18000:raise ValueError('模型输出超过长度限制')
    text=text.strip()
    if text.startswith('```'):
        text=re.sub(r'^```(?:json)?\s*|\s*```$','',text)
    value=json.loads(text)
    if not isinstance(value,dict):raise ValueError('模型必须返回JSON对象')
    return value


def plan(text,remaining):
    value=parse(text)
    # Accept known wire-format variants only; ambiguous or additional fields
    # remain invalid. Every normalized call still passes the permission layer.
    fields=[k for k in ('calls','tool_calls') if k in value]
    if not fields and value=={'ready':True}:return []
    if len(fields)!=1 or set(value)-{fields[0],'ready'}:raise ValueError('规划格式无效：应包含calls和可选ready')
    if 'ready' in value and type(value['ready']) is not bool:raise ValueError('ready必须为布尔值')
    calls=value[fields[0]]
    if not isinstance(calls,list):raise ValueError('calls必须为数组')
    if len(calls)>remaining:raise ValueError('超过本轮剩余工具调用预算：'+str(remaining))
    normalized=[]
    for call in calls:
        if not isinstance(call,dict):raise ValueError('每个工具调用必须为对象')
        if set(call)=={'type','function'} and call['type']=='function':
            call=call['function']
            if not isinstance(call,dict):raise ValueError('function必须为对象')
        names=[k for k in ('tool','tool_name','name') if k in call]
        args=[k for k in ('arguments','args') if k in call]
        if len(names)!=1 or len(args)>1 or set(call)-set(names+args):raise ValueError('工具调用字段无效或存在冲突')
        arguments=call[args[0]] if args else {}
        if isinstance(arguments,str):
            if len(arguments)>5000:raise ValueError('工具参数过长')
            arguments=json.loads(arguments)
        normalized.append(dict(tool=call[names[0]],arguments=arguments))
    return normalized


def planning_diagnostic(text,exc,round_number,attempt,call_index=None):
    """No raw model text, argument values, account facts or credentials in audit."""
    import hashlib
    category='invalid_json' if isinstance(exc,json.JSONDecodeError) else 'invalid_call' if call_index is not None else 'invalid_plan'
    return dict(round=round_number,attempt=attempt,category=category,call_index=call_index,
        reason=str(exc)[:180],response_chars=len(text),response_sha256=hashlib.sha256(text.encode()).hexdigest())


def answer(text,evidence,security_codes=None,dates=None,numeric_facts=None):
    value=parse(text)
    if set(value)-{'conclusion','facts','conditions','risks','citations'}:raise ValueError('回答格式无效')
    for field in ('conclusion','facts','conditions','risks'):
        if not isinstance(value.get(field),str) or len(value[field])>4000:raise ValueError('回答字段无效')
    ids=value.get('citations')
    if not isinstance(ids,list) or len(ids)>24 or any(not isinstance(x,str) or x not in evidence for x in ids):
        raise ValueError('回答引用不属于本轮证据')
    if evidence and not ids:raise ValueError('投资回答缺少证据引用')
    prose=' '.join(value[f] for f in ('conclusion','facts','conditions','risks'))
    from chat_facts import MARKER, resolve
    stripped=MARKER.sub('',prose)
    if '[[fact:' in stripped or ']]' in stripped:raise ValueError('数值引用格式无效')
    prose=stripped
    if re.search(r'(已|已经)(保存|修改|执行|买入|卖出|下单|创建提醒|更新策略|采纳)',prose):
        raise ValueError('模型不得宣称状态变更已经执行')
    # Quantities and prices belong in deterministic cards, not model prose.
    if re.search(r'(?:\d[\d,.]*|[一二三四五六七八九十百千万零点两]+)\s*(元|股|份(?!(?:(?:现有|已有|历史|有效|所选)的?)?(?:方案|报告|资料|记录|证据))|%|％|shares|CNY|RMB|USD)|[¥￥$]\s*\d',prose,re.I):
        raise ValueError('金额、股数、费用和比例请引用程序卡片')
    if security_codes is not None and any(x not in security_codes for x in re.findall(r'(?<!\d)\d{6}(?!\d)',prose)):
        raise ValueError('回答提及未核对的证券代码')
    if dates is not None and any(x not in dates for x in re.findall(r'\d{4}-\d{2}-\d{2}',prose)):
        raise ValueError('回答日期不属于本轮事实')
    return resolve(value,numeric_facts or [])
