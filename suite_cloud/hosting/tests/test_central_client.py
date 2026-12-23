import json
from unittest.mock import patch

import requests
from frappe.tests import UnitTestCase

from suite_cloud.hosting.central import CentralClient, CentralRejectedError

LINK = "https://vm-1.gateway.test/?sid=token"


class TestBenchLink(UnitTestCase):
    def setUp(self) -> None:
        self.answers = {}
        self.enterContext(patch("requests.Session.request", side_effect=self.answer))
        self.client = CentralClient("https://central.test", "key", "secret", "TEAM-1")

    def answer(self, verb: str, url: str, params=None, json=None, **kwargs) -> requests.Response:
        self.assertEqual(url, "https://central.test/api/method/central.api.sso.get_bench_link")
        self.assertEqual(params or json, {"server": "vm-1", "team": "TEAM-1"})
        return self.answers.get(verb, refusal("Not permitted"))

    def test_central_gives_the_link_to_a_post(self) -> None:
        self.answers["POST"] = response(200, {"message": {"url": LINK}})

        self.assertEqual(self.client.get_bench_link("vm-1"), LINK)

    def test_an_older_central_gives_the_link_to_a_get(self) -> None:
        self.answers["GET"] = response(200, {"message": {"url": LINK}})

        self.assertEqual(self.client.get_bench_link("vm-1"), LINK)

    def test_a_refused_link_keeps_the_reason_central_gave(self) -> None:
        self.answers["POST"] = refusal("That server isn't in this team.")

        with self.assertRaisesRegex(CentralRejectedError, "That server isn't in this team."):
            self.client.get_bench_link("vm-1")


def refusal(message: str) -> requests.Response:
    messages = json.dumps([json.dumps({"message": message})])
    return response(403, {"exc_type": "PermissionError", "_server_messages": messages})


def response(status: int, body: dict) -> requests.Response:
    result = requests.Response()
    result.status_code, result._content = status, json.dumps(body).encode()
    return result
