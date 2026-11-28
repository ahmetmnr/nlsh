import unittest

from nlsh.client import ModelError, make_client, parse_json_reply, strip_thinking
from tests.helpers import free_port, make_config
from tests.stub_server import StubServer


class ClientTest(unittest.TestCase):
    def test_chat_ok_and_request_shape(self):
        rules = [{"stage": "gen", "match": "merhaba", "reply": {"command": "echo hi", "note": "x"}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url, temperature=0.1, max_tokens=77)
            result = make_client(cfg).chat([{"role": "user", "content": "merhaba"}])
            self.assertEqual(parse_json_reply(result.text)["command"], "echo hi")
            body = stub.requests[0]["body"]
            self.assertEqual(body["model"], "stub-model")
            self.assertEqual(body["max_tokens"], 77)
            self.assertEqual(body["temperature"], 0.1)
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertFalse(body["stream"])

    def test_json_mode_off(self):
        with StubServer() as stub:
            cfg = make_config(endpoint=stub.url, json_mode=False)
            make_client(cfg).chat([{"role": "user", "content": "x"}])
            self.assertNotIn("response_format", stub.requests[0]["body"])

    def test_think_tags_removed(self):
        rules = [{"match": "", "reply": "<think>hmm, let me think</think>\n{\"command\": \"ls\"}"}]
        with StubServer(rules) as stub:
            result = make_client(make_config(endpoint=stub.url)).chat([{"role": "user", "content": "x"}])
            self.assertEqual(result.text, '{"command": "ls"}')
        self.assertEqual(strip_thinking("<think>unterminated"), "")

    def test_connection_refused_is_turkish_model_error(self):
        cfg = make_config(endpoint=f"http://127.0.0.1:{free_port()}/v1")
        with self.assertRaises(ModelError) as ctx:
            make_client(cfg).chat([{"role": "user", "content": "x"}])
        self.assertIn("bağlanılamadı", str(ctx.exception))

    def test_timeout(self):
        rules = [{"match": "", "reply": "{}", "delay": 2.5}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url, timeout=1.0)
            with self.assertRaises(ModelError) as ctx:
                make_client(cfg).chat([{"role": "user", "content": "x"}])
            self.assertIn("saniye içinde yanıt vermedi", str(ctx.exception))

    def test_unknown_model(self):
        with StubServer() as stub:
            cfg = make_config(endpoint=stub.url, model="yok:1b")
            with self.assertRaises(ModelError) as ctx:
                make_client(cfg).chat([{"role": "user", "content": "x"}])
            self.assertIn("Model kurulu değil: yok:1b", str(ctx.exception))
            self.assertIn("nlsh setup", str(ctx.exception))

    def test_server_error(self):
        rules = [{"match": "", "status": 500, "reply": "boom"}]
        with StubServer(rules) as stub:
            with self.assertRaises(ModelError) as ctx:
                make_client(make_config(endpoint=stub.url)).chat([{"role": "user", "content": "x"}])
            self.assertIn("HTTP 500", str(ctx.exception))

    def test_list_models(self):
        with StubServer(models=["a", "b"]) as stub:
            self.assertEqual(make_client(make_config(endpoint=stub.url)).list_models(), ["a", "b"])

    def test_bad_endpoint_scheme(self):
        with self.assertRaises(ModelError):
            make_client(make_config(endpoint="ftp://x"))
        with self.assertRaises(ModelError) as ctx:
            make_client(make_config(endpoint="unix:///run/nlsh.sock"))
        self.assertIn("seviye 2", str(ctx.exception))

    def test_parse_json_reply(self):
        self.assertEqual(parse_json_reply('{"a": 1}'), {"a": 1})
        self.assertEqual(parse_json_reply('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(parse_json_reply('Sure! {"a": 1} hope it helps'), {"a": 1})
        self.assertIsNone(parse_json_reply("no json here"))
        self.assertIsNone(parse_json_reply("[1, 2]"))
        self.assertIsNone(parse_json_reply(""))


if __name__ == "__main__":
    unittest.main()
