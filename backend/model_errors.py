"""Public, sanitized model failures; never store provider bodies or credentials."""

class AnalysisRequestError(Exception):
    def __init__(self,message,retryable=False):
        super().__init__(message)
        self.retryable=retryable


class ChatModelFailure(Exception):
    """Only sanitized public details may cross the chat API boundary."""
    def __init__(self, stage, reason, retryable=False, kind='model_request'):
        super().__init__(reason)
        self.details=dict(stage=stage,reason=reason,retryable=retryable,kind=kind,
                          next_action='可手动重试本轮；不会自动重试或重复启动研究。')
