from copy import deepcopy
from types import SimpleNamespace as NS

from hoi4_harness.agent.llm.google_provider import GoogleClient
from hoi4_harness.eval import live_conformance as lc


class FakePart:
    def __init__(self, data):
        self.data = data

    def model_dump(self, **kwargs):
        return deepcopy(self.data)


def test_thought_signature_survives_tool_round_trip():
    native_parts = [
        {
            "text": "Starting research.",
        },
        {
            "function_call": {
                "name": "start_research",
                "args": {"technology": "construction1"},
            },
            "thought_signature": "c2lnLTE=",
        },
    ]

    requests = []

    def generate_content(**kwargs):
        requests.append(kwargs)

        return NS(
            candidates=[
                NS(
                    content=NS(parts=[FakePart(p) for p in native_parts]),
                    finish_reason="STOP",
                )
            ],
            function_calls=[
                NS(
                    name="start_research",
                    args={"technology": "construction1"},
                )
            ],
            text="Starting research.",
            usage_metadata=NS(
                prompt_token_count=100 + 40 * len(requests),
                candidates_token_count=10,
            ),
        )

    client = GoogleClient.__new__(GoogleClient)
    client.client = NS(models=NS(generate_content=generate_content))
    client.model = "gemini-test"
    client.max_tokens = 2048
    client.temperature = None

    first = lc.first_call(client)

    assert first.provider_blocks

    lc.check_round_trip(client, first)

    assert len(requests) == 2

    assistant = requests[1]["contents"][1]

    assert assistant["role"] == "model"
    assert assistant["parts"] == native_parts
