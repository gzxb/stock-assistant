"""Provider-side JSON contracts; transport hints never come from model text."""
from contextvars import ContextVar
from copy import deepcopy
from model_errors import AnalysisRequestError

contract=ContextVar('chat_output_contract',default=None)
MODES=('compatible','json_object','json_schema')


class StructuredUnsupported(AnalysisRequestError):
    def __init__(self):
        super().__init__('模型服务明确不支持所选结构化格式；可在模型设置改用兼容方式，或开启格式不支持时降级。本次没有执行该轮工具。',retryable=False)


def settings(body,previous=None):
    previous=previous or {}
    mode=body.get('chat_output_mode',previous.get('chat_output_mode','compatible'))
    fallback=body.get('chat_format_fallback',previous.get('chat_format_fallback',False))
    if mode not in MODES:raise ValueError('对话输出方式无效')
    if type(fallback) is not bool:raise ValueError('格式降级开关须为布尔值')
    return dict(chat_output_mode=mode,chat_format_fallback=fallback)


def strict_arguments(schema,securities,historical=False):
    result=deepcopy(schema);required=set(result.get('required',[]))
    for field,value in result['properties'].items():
        if field=='key':
            if historical:
                # Sold securities remain queryable in the ledger. The local
                # validator checks membership and the session's security scope.
                value['pattern']=r'^(SH|SZ|BJ|OTC)\|(stock|etf|fund)\|[0-9]{6}$'
            elif securities:value['enum']=[s['key'] for s in securities]
        if field=='limit':value['maximum']=50
        if field=='operands':value.update(minItems=2,maxItems=12)
        if field=='quantities':
            # Strict schemas forbid open-ended maps. The current, already
            # scoped security roster defines legal quantity keys instead.
            value=dict(type='object',properties={s['key']:dict(anyOf=[dict(type='string'),dict(type='null')]) for s in securities},
                       required=[s['key'] for s in securities],additionalProperties=False)
        if field not in required:value=dict(anyOf=[value,dict(type='null')])
        result['properties'][field]=value
    result['required']=list(result['properties'])
    return result


def schema_for(stage,catalog,securities,remaining):
    if stage=='planning':
        choices=[]
        for tool in catalog:
            choices.append(dict(type='object',properties=dict(tool=dict(type='string',enum=[tool['name']]),
                arguments=strict_arguments(tool['arguments_schema'],securities,historical=tool['name']=='transactions')),required=['tool','arguments'],additionalProperties=False))
        items=dict(anyOf=choices) if choices else dict(type='object',properties={},required=[],additionalProperties=False)
        return dict(type='object',properties=dict(calls=dict(type='array',items=items,maxItems=max(0,remaining) if choices else 0),
                    ready=dict(type='boolean')),required=['calls','ready'],additionalProperties=False)
    fields={name:dict(type='string',maxLength=4000) for name in ('conclusion','facts','conditions','risks')}
    fields['citations']=dict(type='array',items=dict(type='string'),maxItems=24)
    return dict(type='object',properties=fields,required=list(fields),additionalProperties=False)


def response_format(hint):
    if not hint or hint['mode']=='compatible':return None
    if hint['mode']=='json_object':return dict(type='json_object')
    return dict(type='json_schema',json_schema=dict(name='investment_chat_'+hint['stage'],strict=True,schema=hint['schema']))


def explicitly_unsupported(status,payload):
    if status not in (400,422) or not isinstance(payload,dict):return False
    error=payload.get('error')
    if not isinstance(error,dict):return False
    param=error.get('param');code=error.get('code')
    # Invalid schemas, arbitrary provider prose and unknown HTTP errors must
    # never turn into a second paid request.
    return param in ('response_format','response_format.type') and code in ('unsupported_parameter','unsupported_value','not_supported')
