"""Offline safety checks for held Chiaki keyboard events (never posts real keys)."""

import sys
import unittest
from unittest.mock import patch

import ps5_bridge


class FakeCG:
    def __init__(self, actions):
        self.actions = actions

    def CGEventCreateKeyboardEvent(self, source, key_code, down):
        event = "down" if down else "up"
        self.actions.append(("create", key_code, event))
        return event

    def CGEventPost(self, tap, event):
        self.actions.append(("post", tap, event))


class FakeCF:
    def __init__(self, actions):
        self.actions = actions

    def CFRelease(self, event):
        self.actions.append(("release", event))


class FakeAX:
    def __init__(self, trusted=True):
        self.trusted = trusted

    def AXIsProcessTrusted(self):
        return self.trusted


class HeldKeyTests(unittest.TestCase):
    def test_down_hold_up_and_both_events_released(self):
        actions = []
        graphics = (FakeCG(actions), FakeCF(actions), FakeAX())
        with patch.object(ps5_bridge, "_load_graphics", return_value=graphics), \
             patch.object(ps5_bridge.time, "sleep", side_effect=lambda seconds: actions.append(("sleep", seconds))):
            ps5_bridge._post_held_key(36, 150)
        self.assertEqual(actions, [
            ("create", 36, "down"), ("create", 36, "up"),
            ("post", 0, "down"), ("sleep", 0.15), ("post", 0, "up"),
            ("release", "down"), ("release", "up"),
        ])

    def test_key_up_is_posted_if_hold_is_interrupted(self):
        actions = []
        graphics = (FakeCG(actions), FakeCF(actions), FakeAX())
        with patch.object(ps5_bridge, "_load_graphics", return_value=graphics), \
             patch.object(ps5_bridge.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ps5_bridge._post_held_key(51, 100)
        self.assertIn(("post", 0, "up"), actions)
        self.assertEqual(actions[-2:], [("release", "down"), ("release", "up")])

    def test_untrusted_process_posts_nothing(self):
        actions = []
        graphics = (FakeCG(actions), FakeCF(actions), FakeAX(False))
        with patch.object(ps5_bridge, "_load_graphics", return_value=graphics):
            with self.assertRaisesRegex(RuntimeError, "Accessibility"):
                ps5_bridge._post_held_key(36, 100)
        self.assertEqual(actions, [])

    def test_up_is_the_only_new_button_and_stream_is_rechecked(self):
        with patch.object(ps5_bridge, "_stream_pid", side_effect=[27597, 27597]) as stream, \
             patch.object(ps5_bridge, "_run", return_value="27597") as apple, \
             patch.object(ps5_bridge, "_post_held_key") as held:
            ps5_bridge.press("up", duration_ms=180)
        self.assertEqual(stream.call_count, 2)
        self.assertIn("unix id is 27597", apple.call_args.args[0])
        held.assert_called_once_with(126, 180)
        with patch.object(ps5_bridge, "_stream_pid") as no_stream:
            with self.assertRaises(ValueError):
                ps5_bridge.press("down")
            no_stream.assert_not_called()

    def test_focus_script_activates_chiaki_before_requiring_a_window(self):
        script = ps5_bridge._script(27597)
        activate = script.index("set frontmost of targetApp to true")
        self.assertLess(activate, script.index("Chiaki has no visible stream window"))
        self.assertLess(activate, script.index("Chiaki did not become the frontmost"))
        self.assertIn("(count of windows of targetApp) is greater than 0", script)

    @unittest.skipUnless(sys.platform == "darwin", "macOS CoreGraphics only")
    def test_native_event_objects_can_be_created_without_posting(self):
        cg, cf, _ = ps5_bridge._load_graphics()
        down = cg.CGEventCreateKeyboardEvent(None, 36, True)
        up = cg.CGEventCreateKeyboardEvent(None, 36, False)
        self.assertTrue(down)
        self.assertTrue(up)
        cf.CFRelease(down)
        cf.CFRelease(up)


if __name__ == "__main__":
    unittest.main()
