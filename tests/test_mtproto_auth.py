import asyncio
import logging
import unittest
from types import SimpleNamespace

from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)

from app.mtproto_auth import (
    AuthFlow, AuthState, SessionStatus, explain_error,
)

OWNER = 111
STRANGER = 222


class FakeAuthClient:
    def __init__(self, script=None, gate=None, send_error=None):
        self.session = SimpleNamespace(save=lambda: "SESSION")
        self.script = list(script or [])
        self.gate = gate
        self.send_error = send_error
        self.disconnected = 0
        self.sign_in_calls = []

    async def connect(self):
        if self.gate:
            await self.gate.wait()

    async def disconnect(self):
        self.disconnected += 1

    async def send_code_request(self, phone):
        if self.send_error:
            raise self.send_error
        return SimpleNamespace(phone_code_hash="HASH")

    async def sign_in(self, phone=None, code=None, *, password=None, phone_code_hash=None):
        self.sign_in_calls.append((phone, code, password, phone_code_hash))
        action = self.script.pop(0) if self.script else None
        if isinstance(action, BaseException):
            raise action
        return SimpleNamespace()

    async def is_user_authorized(self):
        return True


def make_flow(client, saved=None, clock=None):
    saved = saved if saved is not None else []
    kwargs = {}
    if clock:
        kwargs["clock"] = clock
    return AuthFlow(
        OWNER, client_factory=lambda: client, saver=saved.append,
        key_check=lambda: None, **kwargs,
    )


class AuthFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_happy_path_saves_session_and_disconnects(self):
        client = FakeAuthClient()
        saved = []
        flow = make_flow(client, saved)
        started = await flow.start(OWNER, "+79990000000")
        self.assertTrue(started.ok)
        self.assertEqual(flow.state, AuthState.WAIT_CODE)
        self.assertTrue(flow.awaiting(OWNER))
        self.assertFalse(flow.awaiting(STRANGER))
        result = await flow.submit_code(OWNER, "1-2-3-4-5")
        self.assertTrue(result.ok and result.done)
        self.assertEqual(client.sign_in_calls[0][1], "12345")
        self.assertEqual(saved, [client.session])
        self.assertEqual(flow.state, AuthState.IDLE)
        self.assertGreaterEqual(client.disconnected, 1)

    async def test_two_factor_with_one_wrong_password(self):
        client = FakeAuthClient(script=[
            SessionPasswordNeededError(None),
            PasswordHashInvalidError(None),
            None,
        ])
        saved = []
        flow = make_flow(client, saved)
        await flow.start(OWNER, "+79990000000")
        step = await flow.submit_code(OWNER, "1 2 3 4 5")
        self.assertEqual(step.state, AuthState.WAIT_PASSWORD)
        bad = await flow.submit_password(OWNER, "wrong")
        self.assertFalse(bad.ok)
        self.assertEqual(flow.state, AuthState.WAIT_PASSWORD)
        good = await flow.submit_password(OWNER, "right")
        self.assertTrue(good.done)
        self.assertEqual(len(saved), 1)

    async def test_invalid_code_three_times_resets_flow(self):
        client = FakeAuthClient(script=[PhoneCodeInvalidError(None)] * 3)
        flow = make_flow(client)
        await flow.start(OWNER, "+79990000000")
        first = await flow.submit_code(OWNER, "11111")
        self.assertEqual(flow.state, AuthState.WAIT_CODE)
        self.assertFalse(first.ok)
        await flow.submit_code(OWNER, "11111")
        last = await flow.submit_code(OWNER, "11111")
        self.assertEqual(flow.state, AuthState.IDLE)
        self.assertFalse(last.ok)
        self.assertGreaterEqual(client.disconnected, 1)

    async def test_expired_code_resets_flow(self):
        client = FakeAuthClient(script=[PhoneCodeExpiredError(None)])
        flow = make_flow(client)
        await flow.start(OWNER, "+79990000000")
        result = await flow.submit_code(OWNER, "12345")
        self.assertFalse(result.ok)
        self.assertEqual(flow.state, AuthState.IDLE)

    async def test_short_input_does_not_call_telegram(self):
        client = FakeAuthClient()
        flow = make_flow(client)
        await flow.start(OWNER, "+79990000000")
        result = await flow.submit_code(OWNER, "12")
        self.assertFalse(result.ok)
        self.assertEqual(client.sign_in_calls, [])
        self.assertEqual(flow.state, AuthState.WAIT_CODE)

    async def test_non_owner_is_rejected(self):
        client = FakeAuthClient()
        flow = make_flow(client)
        self.assertFalse((await flow.start(STRANGER, "+79990000000")).ok)
        self.assertEqual(flow.state, AuthState.IDLE)
        await flow.start(OWNER, "+79990000000")
        self.assertFalse((await flow.submit_code(STRANGER, "12345")).ok)
        self.assertEqual(client.sign_in_calls, [])

    async def test_flood_wait_on_send_code(self):
        client = FakeAuthClient(send_error=FloodWaitError(None, capture=42))
        flow = make_flow(client)
        result = await flow.start(OWNER, "+79990000000")
        self.assertFalse(result.ok)
        self.assertIn("42", result.message)
        self.assertEqual(flow.state, AuthState.IDLE)

    async def test_parallel_start_is_rejected(self):
        gate = asyncio.Event()
        client = FakeAuthClient(gate=gate)
        flow = make_flow(client)
        first = asyncio.create_task(flow.start(OWNER, "+79990000000"))
        for _ in range(5):
            await asyncio.sleep(0)
        second = await flow.start(OWNER, "+79990000000")
        self.assertFalse(second.ok)
        gate.set()
        self.assertTrue((await first).ok)

    async def test_flow_expires_after_ttl(self):
        now = [0.0]
        client = FakeAuthClient()
        flow = make_flow(client, clock=lambda: now[0])
        await flow.start(OWNER, "+79990000000")
        now[0] = 10_000
        self.assertFalse(flow.awaiting(OWNER))
        result = await flow.submit_code(OWNER, "12345")
        self.assertFalse(result.ok)
        self.assertEqual(client.sign_in_calls, [])

    async def test_valid_session_skips_new_authorization(self):
        def forbidden():
            raise AssertionError("client must not be created")

        flow = AuthFlow(OWNER, client_factory=forbidden, key_check=lambda: None)

        async def checker():
            return SessionStatus(True, True)

        result = await flow.begin(OWNER, "+79990000000", checker=checker)
        self.assertTrue(result.already)
        self.assertEqual(flow.state, AuthState.IDLE)

    async def test_replace_ignores_valid_session(self):
        client = FakeAuthClient()
        flow = make_flow(client)

        async def checker():
            raise AssertionError("must not be consulted on replace")

        result = await flow.begin(OWNER, "+79990000000", replace=True, checker=checker)
        self.assertTrue(result.ok)
        self.assertEqual(flow.state, AuthState.WAIT_CODE)

    async def test_secrets_never_reach_logs(self):
        client = FakeAuthClient(script=[SessionPasswordNeededError(None), None])
        flow = make_flow(client)
        with self.assertNoLogs(level=logging.DEBUG):
            await flow.start(OWNER, "+79990000000")
            await flow.submit_code(OWNER, "98765")
            await flow.submit_password(OWNER, "hunter2")


class ExplainErrorTests(unittest.TestCase):
    def test_flood_wait_mentions_seconds(self):
        self.assertIn("30", explain_error(FloodWaitError(None, capture=30)))

    def test_timeout_is_network_error(self):
        self.assertIn("нет связи", explain_error(TimeoutError()))


if __name__ == "__main__":
    unittest.main()
