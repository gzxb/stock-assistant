"""Per-request optional provider usage without changing legacy return tuples."""
from contextvars import ContextVar

current=ContextVar('chat_model_metrics',default=None)


def capture(payload):
    target=current.get()
    if target is None:return
    usage=payload.get('usage')
    if not isinstance(usage,dict):return
    safe={k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens')
          if type(usage.get(k)) is int and 0<=usage[k]<10**10}
    if safe:target['tokens']=safe
