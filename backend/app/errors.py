class DomainError(Exception):
    def __init__(self, message, status=409, code="INVALID_STATE"):
        self.message = message
        self.status = status
        self.code = code
        super().__init__(message)


class IntegrationUnavailable(Exception):
    """无法读取外部来源。不得伪装为空列表。"""


class IntegrationNotConfigured(IntegrationUnavailable):
    """接口或认证尚未接入。"""


class IntegrationNoData(IntegrationUnavailable):
    """接口未返回查询结果；不同于成功的空列表。"""


class DeliveryRejected(Exception):
    """确定没有发出的推送，可安全重试。未知结果不使用此异常。"""
