import unittest

from pipeline.mt import BaiduProvider, VolcengineProvider


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse(self.responses.pop(0))


class TranslationProviderTests(unittest.TestCase):
    def test_baidu_uses_token_then_translation(self):
        session = FakeSession([{"access_token": "token"}, {"trans_result": [{"dst": "你好"}]}])
        provider = BaiduProvider("api", "secret", session=session)
        self.assertEqual(provider.translate("hello", "en", "zh"), "你好")
        self.assertEqual(len(session.calls), 2)

    def test_volcengine_parses_translation_list(self):
        session = FakeSession(
            [{"code": 20000000, "data": {"translation_list": [{"translation": "你好"}]}}]
        )
        provider = VolcengineProvider("api", session=session)
        self.assertEqual(provider.translate("hello", "en", "zh"), "你好")
        self.assertEqual(session.calls[0][1]["json"]["text_list"], ["hello"])


if __name__ == "__main__":
    unittest.main()
