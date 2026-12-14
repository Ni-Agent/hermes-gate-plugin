"""Standalone unit tests for the single-file Gate Hermes plugin."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, is_dataclass
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


def _install_hermes_stubs():
    if 'gateway.platforms.base' in sys.modules:
        return

    gateway = types.ModuleType('gateway')
    gateway_config = types.ModuleType('gateway.config')
    gateway_platforms = types.ModuleType('gateway.platforms')
    gateway_platforms_base = types.ModuleType('gateway.platforms.base')
    gateway_platforms_event = types.ModuleType('gateway.platforms.event')
    gateway_platforms_shared = types.ModuleType('gateway.platforms._shared')
    hermes_cli = types.ModuleType('hermes_cli')
    hermes_cli_config = types.ModuleType('hermes_cli.config')
    agent = types.ModuleType('agent')
    agent_redact = types.ModuleType('agent.redact')

    class Platform:
        def __init__(self, value: str):
            self.value = value

    @dataclass
    class PlatformConfig:
        enabled: bool = True

    @dataclass
    class SendResult:
        success: bool
        message_id: str = ''

    @dataclass
    class SessionSource:
        chat_id: str
        chat_type: str = 'service'
        user_id: str | None = None
        message_id: str | None = None

    @dataclass
    class MessageEvent:
        text: str
        source: SessionSource
        message_id: str
        timestamp: object
        internal: bool = False
        allow_gateway_control: bool = False

    class BasePlatformAdapter:
        def __init__(self, config, platform):
            self.config = config
            self.platform = platform
            self.connected = False

        def _mark_connected(self):
            self.connected = True

        def _mark_disconnected(self):
            self.connected = False

        def build_source(self, **kwargs):
            return SessionSource(**kwargs)

        async def handle_message(self, event):
            raise NotImplementedError

    gateway_config.Platform = Platform
    gateway_config.PlatformConfig = PlatformConfig
    gateway_platforms_base.BasePlatformAdapter = BasePlatformAdapter
    gateway_platforms_base.SendResult = SendResult
    gateway_platforms_event.MessageEvent = MessageEvent
    gateway_platforms_shared.get_scoped_secret = lambda key: None
    hermes_cli_config.load_config_readonly = lambda: {'display': {'busy_input_mode': 'steer'}}
    agent_redact.redact_sensitive_text = lambda text, **kw: text

    for name, mod in [
        ('gateway', gateway),
        ('gateway.config', gateway_config),
        ('gateway.platforms', gateway_platforms),
        ('gateway.platforms.base', gateway_platforms_base),
        ('gateway.platforms.event', gateway_platforms_event),
        ('gateway.platforms._shared', gateway_platforms_shared),
        ('hermes_cli', hermes_cli),
        ('hermes_cli.config', hermes_cli_config),
        ('agent', agent),
        ('agent.redact', agent_redact),
    ]:
        sys.modules.setdefault(name, mod)


_install_hermes_stubs()

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('hermes_gate_plugin', ROOT / '__init__.py')
PLUGIN = importlib.util.module_from_spec(SPEC)
sys.modules['hermes_gate_plugin'] = PLUGIN
SPEC.loader.exec_module(PLUGIN)

from gateway.config import PlatformConfig


class FakeContext:
    def __init__(self, config=None):
        self.config = config or {}
        self.platforms = {}
        self.tools = {}
        self.prompt_sections = {}

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def spawn_task(self, coro, **kwargs):
        return asyncio.create_task(coro)

    def register_platform(self, **kwargs):
        self.platforms[kwargs['name']] = kwargs

    def register_tool(self, **kwargs):
        self.tools[kwargs['name']] = kwargs

    def register_system_prompt_section(self, section_id, content, **kwargs):
        self.prompt_sections[section_id] = (content, kwargs)


class GatePluginTests(unittest.TestCase):
    def test_client_origin_and_token_validation(self):
        client = PLUGIN.GateClient('https://gate.example/', 'secret-token')
        self.assertTrue(is_dataclass(client))
        self.assertEqual(client.base_url, 'https://gate.example')
        self.assertNotIn('secret-token', repr(client))
        self.assertNotIn('secret-token', str(PLUGIN.GateError(401, {'error': 'secret-token'})))

        for bad_origin in (
            'http://gate.example',
            'http://localhost:18084',
            'https://user@gate.example',
            'https://gate.example/path',
            'https://gate.example?x=1',
            'https://gate.example#frag',
            'https://gate.example\n',
        ):
            with self.subTest(origin=bad_origin), self.assertRaises(ValueError):
                PLUGIN.GateClient(bad_origin, 'tok', allow_loopback_http=True)

        with self.assertRaises(ValueError):
            PLUGIN.GateClient('http://127.0.0.1:18084', 'tok')
        PLUGIN.GateClient('http://127.0.0.1:18084', 'tok', allow_loopback_http=True)
        PLUGIN.GateClient('http://[::1]:18084', 'tok', allow_loopback_http=True)

        for bad_token in ('', 'has space', 'bad\r\nheader', 'non-ascii-\u00e9'):
            with self.subTest(token=bad_token), self.assertRaises(ValueError):
                PLUGIN.GateClient('https://gate.example', bad_token)

    def test_routes_and_delivery_ids_are_clean_and_deterministic(self):
        r1 = PLUGIN.task_route('https://gate.example/', 'agent:prometheus', 'gate:tk:one')
        r2 = PLUGIN.task_route('https://gate.example', 'agent:prometheus', 'gate:tk:one')
        r3 = PLUGIN.task_route('https://gate.example', 'agent:prometheus', 'gate:tk:two')
        self.assertEqual(r1, r2)
        self.assertNotEqual(r1, r3)
        self.assertTrue(r1.startswith('gate-'))
        self.assertEqual(len(r1), 69)
        self.assertEqual(PLUGIN.delivery_id('gate:tk:one', 3), 'gate:tk:one:3')

    def test_policy_accepts_steer_and_queue_rejects_interrupt(self):
        cases = [
            ('steer', '', {}, True),
            ('queue', '', {}, True),
            ('steer', 'queue', {}, True),
            ('interrupt', '', {}, False),
            ('', '', {}, False),
            ('steer', 'interrupt', {}, False),
            ('steer', '', {'HERMES_GATEWAY_BUSY_INPUT_MODE': 'interrupt'}, False),
            ('interrupt', '', {'HERMES_GATEWAY_BUSY_INPUT_MODE': 'steer'}, True),
        ]
        for mode, legacy, env, ok in cases:
            with self.subTest(mode=mode, legacy=legacy, env=env), \
                    patch('hermes_cli.config.load_config_readonly', return_value={'display': {'busy_input_mode': mode, 'busy_text_mode': legacy}}), \
                    patch('gateway.platforms._shared.get_scoped_secret', side_effect=lambda k: env.get(k)):
                if ok:
                    PLUGIN.require_busy_policy()
                else:
                    with self.assertRaises(ValueError):
                        PLUGIN.require_busy_policy()

    def test_prompt_section_is_platform_scoped(self):
        self.assertEqual(PLUGIN.prompt_for_session({'platform': 'gate'}), PLUGIN.TASK_SESSION_PROMPT)
        for platform in ('telegram', 'cli', 'desktop', '', None):
            self.assertEqual(PLUGIN.prompt_for_session({'platform': platform}), PLUGIN.GENERAL_PROMPT)
        self.assertEqual(PLUGIN.prompt_for_session(None), PLUGIN.GENERAL_PROMPT)

    def test_register_exposes_gate_call_platform_and_dynamic_prompt(self):
        ctx = FakeContext({'url': 'https://gate.example'})
        with patch('gateway.platforms._shared.get_scoped_secret', side_effect=lambda k: 'tok' if k == 'GATE_TOKEN' else None), \
                patch('hermes_cli.config.load_config_readonly', return_value={'display': {'busy_input_mode': 'steer'}}):
            PLUGIN.register(ctx)
            self.assertEqual(set(ctx.tools), {'gate_call'})
            self.assertEqual(ctx.tools['gate_call']['toolset'], 'gate')
            self.assertIn('gate', ctx.platforms)
            self.assertTrue(ctx.platforms['gate']['validate_config']())
            content, _ = ctx.prompt_sections['gate.scope']
            self.assertTrue(callable(content))
            self.assertEqual(content({'platform': 'gate'}), PLUGIN.TASK_SESSION_PROMPT)
            self.assertEqual(content({'platform': 'desktop'}), PLUGIN.GENERAL_PROMPT)

    def test_gate_call_scrubs_bearer_token_in_errors(self):
        ctx = FakeContext({'url': 'https://gate.example'})
        mock_client = Mock()
        mock_client.token = 'super-secret'
        mock_client.rpc.side_effect = PLUGIN.GateError(401, {'error': 'bad super-secret', 'nested': ['x-super-secret']})
        with patch.object(PLUGIN, 'GateClient', return_value=mock_client), \
                patch('gateway.platforms._shared.get_scoped_secret', return_value='super-secret'):
            PLUGIN.register(ctx)
            raw = ctx.tools['gate_call']['handler']({'operation': 'read_resource', 'arguments': {'id': 'gate:tk:1'}})
        self.assertEqual(json.loads(raw), {'status': 401, 'data': {'error': 'bad <redacted>', 'nested': ['x-<redacted>']}})

    def test_dispatch_uses_same_route_for_updates_and_reassignment_without_control(self):
        async def run():
            client = Mock()
            client.base_url = 'https://gate.example'
            client.token = 'secret-token'
            adapter = PLUGIN.GateAdapter(PlatformConfig(enabled=True), lambda: client, Mock())
            adapter.identity = 'agent:prometheus'
            seen_events = []

            async def handle(event):
                seen_events.append(event)

            adapter.handle_message = handle
            t1 = {'id': 'gate:tk:demo', 'assignee': 'agent:prometheus', 'status': 'ready',
                  'execution_revision': 1, 'execution_updated_at': '2026-12-14T10:00:00Z'}
            await adapter._dispatch(t1)
            await adapter._dispatch(dict(t1, status='in_progress', execution_revision=2))
            await adapter._dispatch(dict(t1, assignee='agent:other', status='in_progress', execution_revision=3),
                                    previous_assignee='agent:prometheus')
            for status in ('triage', 'blocked', 'done'):
                await adapter._dispatch(dict(t1, status=status, execution_revision=4))
                await adapter._dispatch(dict(t1, assignee='agent:other', status=status, execution_revision=4),
                                        previous_assignee='agent:prometheus')

            self.assertEqual(len(seen_events), 3)
            route = PLUGIN.task_route('https://gate.example', 'agent:prometheus', 'gate:tk:demo')
            self.assertEqual([e.source.chat_id for e in seen_events], [route, route, route])
            self.assertEqual([e.message_id for e in seen_events], ['gate:tk:demo:1', 'gate:tk:demo:2', 'gate:tk:demo:3'])
            self.assertTrue(all(not e.allow_gateway_control and not e.internal for e in seen_events))
            self.assertIn('reassigned away', seen_events[2].text)

        asyncio.run(run())

    def test_listen_resets_backoff_after_ready(self):
        async def run():
            client = Mock()
            client.base_url = 'https://gate.example'
            client.token = 'secret-token'
            adapter = PLUGIN.GateAdapter(PlatformConfig(enabled=True), lambda: client, Mock())
            adapter.identity = 'agent:prometheus'

            async def noop(ev):
                return None

            adapter.handle_message = noop
            sleeps = []
            attempts = 0

            async def fake_connection(on_ready=None):
                nonlocal attempts
                attempts += 1
                if attempts in (1, 2):
                    raise ConnectionError('transient')
                if attempts == 3:
                    on_ready()
                    raise ConnectionError('dropped later')
                raise asyncio.CancelledError()

            async def fake_sleep(delay):
                sleeps.append(delay)

            with patch.object(adapter, '_connection', side_effect=fake_connection), \
                    patch.object(PLUGIN.asyncio, 'sleep', side_effect=fake_sleep):
                with self.assertRaises(asyncio.CancelledError):
                    await adapter._listen()
            self.assertEqual(sleeps, [0.25, 0.5, 0.25])

        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
