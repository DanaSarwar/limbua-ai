"""Every model request is measured before sending; an oversized one is never sent."""

import asyncio
from dataclasses import replace
import unittest
from unittest.mock import AsyncMock, patch

from questionnaire import request_budget
from questionnaire.model_client import model_settings
from questionnaire.model_request import request_model
from tests import FIXTURE_SERVER


def messages(characters, images=0):
    content = [{"type": "text", "text": "x" * characters}]
    content += [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}] * images
    return [{"role": "system", "content": "rules"}, {"role": "user", "content": content}]


class NeverCalledClient:
    def with_options(self, **_):
        raise AssertionError("an oversized request must not reach the model")


class RequestBudgetTests(unittest.TestCase):
    settings = replace(model_settings(FIXTURE_SERVER), context_tokens=100_000)

    def test_estimate_counts_text_and_pictures_on_the_high_side(self):
        estimate = request_budget.estimate_tokens(messages(32_000, images=2))
        self.assertGreaterEqual(estimate, 32_000 / 3.5 + 2 * 1_950)

    def test_budget_leaves_room_for_the_reply_and_a_margin(self):
        self.assertEqual(request_budget.input_budget(self.settings, 12_000), 100_000 - 12_000 - 3_000)

    def test_oversized_request_is_refused_without_sending(self):
        with patch.object(request_budget, "exact_tokens", AsyncMock(return_value=95_000)):
            reply = asyncio.run(request_model(client=NeverCalledClient(), configuration=self.settings,
                messages=messages(400_000), response_format={"type": "json_object"}, timeout=5, max_tokens=12_000))
        self.assertEqual(reply.reason, "request_exceeds_budget")
        self.assertIsNone(reply.text)
        self.assertIn("request_budget.85000", reply.issues)

    def test_exact_count_decides_near_the_limit(self):
        # The estimate is above the budget, but the server's tokenizer says it fits.
        size = asyncio.run(self._measure(exact=80_000, characters=300_000))
        self.assertTrue(size.fits)
        self.assertEqual(size.tokens, 80_000)

    def test_small_requests_need_no_exact_count(self):
        counter = AsyncMock(return_value=1)
        with patch.object(request_budget, "exact_tokens", counter):
            size = asyncio.run(request_budget.measure_request(self.settings, messages(10_000), reply_tokens=12_000))
        counter.assert_not_called()
        self.assertTrue(size.fits)

    def test_without_a_tokenizer_the_estimate_decides(self):
        size = asyncio.run(self._measure(exact=None, characters=300_000))
        self.assertFalse(size.fits)

    async def _measure(self, *, exact, characters):
        with patch.object(request_budget, "exact_tokens", AsyncMock(return_value=exact)):
            return await request_budget.measure_request(self.settings, messages(characters), reply_tokens=12_000)


class ContextWindowSettingTests(unittest.TestCase):
    def test_qwen_default_and_explicit_window(self):
        self.assertEqual(model_settings(FIXTURE_SERVER).context_tokens, 262144)
        self.assertEqual(model_settings({**FIXTURE_SERVER, "LIMBUA_MODEL_CONTEXT_TOKENS": "131072"}).context_tokens, 131072)
        with self.assertRaises(ValueError):
            model_settings({**FIXTURE_SERVER, "LIMBUA_MODEL_CONTEXT_TOKENS": "lots"})


if __name__ == "__main__":
    unittest.main()


class KnowledgeLimitTests(unittest.TestCase):
    def test_the_knowledge_ceiling_follows_the_model_window(self):
        from questionnaire.assistant_knowledge import knowledge_context_limit
        self.assertEqual(knowledge_context_limit(262_144), int(262_144 * 3.2 * 1.5))     # Qwen: about 1.26M
        self.assertLess(knowledge_context_limit(128_000), knowledge_context_limit(262_144))
        self.assertGreater(knowledge_context_limit(1_000_000), 4_000_000)                # a 1M-token model
