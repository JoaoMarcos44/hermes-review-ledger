"""Provider protocol tests using only local bytes and synthetic child processes."""
from pathlib import Path
import io
import json
import sys
import unittest
from unittest.mock import patch

from anaconda_harness import codex


def events(*items):
    stream = io.BytesIO()
    for item in items:
        stream.write(json.dumps(item).encode() + b"\n")
    return stream


class CodexTests(unittest.TestCase):
    def test_completed_text_turn(self):
        codex.check_events(events({"type": "thread.started"}, {"type": "turn.started"},
                                  {"type": "item.completed", "item": {"type": "agent_message"}},
                                  {"type": "turn.completed"}))

    def test_failed_truncated_or_non_text_turn(self):
        for event in ({"type": "turn.failed"}, {"type": "error"},
                      {"type": "item.started", "item": {"type": "command_execution"}},
                      {"type": "item.completed", "item": {"type": "mcp_tool_call"}},
                      {"type": "item.updated", "item": None}, []):
            with self.subTest(event=event), self.assertRaises(ValueError):
                codex.check_events(events(event, {"type": "turn.completed"}))
        with self.assertRaises(ValueError):
            codex.check_events(events({"type": "turn.started"}))
        with patch.object(codex, "MAX_EVENTS_BYTES", 1), self.assertRaises(ValueError):
            codex.check_events(events({"type": "turn.completed"}))

    def test_timeout_stops_owned_process(self):
        with (patch.object(codex, "executable", return_value=[sys.executable, "-c", "import time; time.sleep(15)"]),
              patch.object(codex, "TIMEOUT_SECONDS", 0.2), self.assertRaisesRegex(ValueError, "excedeu")):
            codex.review({"a.py": "# teste"}, "fixture", False)

    def test_schema_and_no_missing_final_message(self):
        schema = json.loads(Path(codex.SCHEMA).read_text(encoding="utf-8"))
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        self.assertFalse(schema["additionalProperties"])
        command = "print('{\"type\":\"turn.completed\"}')"
        with (patch.object(codex, "executable", return_value=[sys.executable, "-c", command]),
              self.assertRaisesRegex(ValueError, "ausente")):
            codex.review({"a.py": "# teste"}, "fixture", False)
