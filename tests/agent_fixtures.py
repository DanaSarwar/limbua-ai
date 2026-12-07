"""Explicit synthetic correction/verification replies; never accuracy evidence."""

import json

from questionnaire.document_verification import selected_claims
from tests.test_discovery import combined_reply, response


def document_coordinates(payload, location):
    values = location['coordinates']
    names = payload['document']['coordinate_formats'][values[0]]
    return dict(zip(names, values[1:], strict=True))


def request_payload(request):
    content = request["messages"][-1]["content"]
    return json.loads(content[0]["text"] if isinstance(content, list) else content)


def supported_verification(payload):
    """Declare support for fixtures whose intended evidence is specified by tests."""
    return {"plan_id": payload["plan_id"], "mc": .99, "ac": .99, "native_ok": True,
        "verdicts": {item["id"]: {"claims": list(selected_claims(item)),
            "check": "Fixture explicitly specifies this question and supporting claim.", "reason": "supported",
            **({'requirements':{requirement['id']:{'claims':list(selected_claims(requirement)),
                'check':'Fixture explicitly supports this literal required component.','reason':'supported'}
                for requirement in item['requirements']}} if item.get('requirements') else {})}
        for item in payload["inspection"]["questions"] if item["status"] == "proposed"},
        "target_decisions": []}


async def verify_fixture(request):
    """Answer only the verdict slots this (possibly batched) request asks for."""
    payload = request_payload(request)
    assert payload["stage"] == "verify"
    required = set(request["response_format"]["json_schema"]["schema"]["properties"]["verdicts"]["required"])
    reply = supported_verification(payload)
    reply["verdicts"] = {identifier: verdict for identifier, verdict in reply["verdicts"].items()
                         if identifier in required}
    return response(reply)


async def keep_fixture(request):
    payload = request_payload(request)
    return response({"field_edits": {item["id"]: None for item in payload["inspection"]["questions"]},
        "fields": [], "target_decisions": [], "remove_question_ids": []})


def complete_agent_replies(replies):
    """Add explicit no-change and supported verdict steps to a one-reply fixture."""
    replies = list(replies)
    if len(replies) != 1:
        return replies
    return [*replies, keep_fixture, verify_fixture]


def agent_replies(fields):
    return complete_agent_replies([combined_reply(fields)])
