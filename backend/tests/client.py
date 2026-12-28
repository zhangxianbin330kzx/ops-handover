"""Use Flask's native client while keeping the existing HTTP assertions concise."""
import json


class Response:
    def __init__(self, response):
        self.response = response

    @property
    def text(self):
        return self.response.get_data(as_text=True)

    @property
    def content(self):
        return self.response.get_data()

    def json(self):
        return json.loads(self.text)

    def __getattr__(self, name):
        return getattr(self.response, name)


class TestClient:
    __test__ = False

    def __init__(self, app):
        self.app = app
        app.testing = True

    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        return False

    def request(self, method, path, **kwargs):
        if "params" in kwargs:
            kwargs["query_string"] = kwargs.pop("params")
        if "json" in kwargs:
            kwargs["data"] = json.dumps(kwargs.pop("json"), ensure_ascii=False).encode("utf-8")
            kwargs.setdefault("content_type", "application/json")
        if "content" in kwargs:
            kwargs["data"] = kwargs.pop("content")
        # A fresh native client per request avoids sharing preserved Flask request
        # contexts or cookies between the concurrent callers used by the tests.
        native = self.app.test_client(use_cookies=False)
        return Response(native.open(path, method=method, buffered=True, **kwargs))

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)
