"""Public, sanitized model failures; never store provider bodies or credentials."""

class AnalysisRequestError(Exception):
    def __init__(self,message,retryable=False):
        super().__init__(message)
        self.retryable=retryable
