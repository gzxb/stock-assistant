"""Reserved-port fallback without starting jobs or changing system networking."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from main import bind_local, saved_port, main


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'server.json'

    def test_invalid_or_missing_state_cannot_choose_nonlocal_addresses(self):
        self.assertEqual(saved_port(self.path),8765)
        for value in ({'port':True},{'port':80},{'port':70000},{'port':'18765'},[],{'url':'https://example.invalid'}):
            self.path.write_text(json.dumps(value),encoding='utf-8')
            self.assertEqual(saved_port(self.path),8765)
        self.path.write_text(json.dumps({'port':18765}),encoding='utf-8-sig')
        self.assertEqual(saved_port(self.path),18765)

    def test_reserved_default_uses_loopback_fallback_and_closes_rejected_socket(self):
        blocked=MagicMock();blocked.bind.side_effect=PermissionError('reserved')
        available=MagicMock()
        with patch('main.socket.socket',side_effect=[blocked,available]),patch('main.create_app') as create:
            port,listener=bind_local(self.path)
        self.assertEqual(port,18765);self.assertIs(listener,available)
        blocked.close.assert_called_once();available.bind.assert_called_once_with(('127.0.0.1',18765))
        available.listen.assert_called_once();create.assert_not_called()

    def test_saved_port_is_reused_and_all_busy_ports_fail_before_app_startup(self):
        self.path.write_text('{"port":18766}',encoding='utf-8')
        listener=MagicMock()
        with patch('main.socket.socket',return_value=listener):
            self.assertEqual(bind_local(self.path)[0],18766)
        listener.bind.assert_called_once_with(('127.0.0.1',18766))
        blocked=MagicMock();blocked.bind.side_effect=OSError('busy')
        with patch('main.socket.socket',return_value=blocked),patch('main.create_app') as create:
            with self.assertRaises(RuntimeError):bind_local(self.path)
        self.assertEqual(blocked.close.call_count,11);create.assert_not_called()

    def test_entrypoint_never_initializes_jobs_if_binding_fails(self):
        with patch('main.bind_local',side_effect=RuntimeError('no local port')),patch('main.create_app') as create:
            with self.assertRaises(RuntimeError):main()
        create.assert_not_called()
