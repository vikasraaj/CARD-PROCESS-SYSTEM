import os
import unittest
from unittest import mock

from app import ezcad


class WindowMatchTests(unittest.TestCase):
    def test_title_match(self) -> None:
        self.assertTrue(ezcad.is_ezcad_window("EzCad2 - file.ezd"))

    def test_process_match_when_title_is_file_name(self) -> None:
        # EZCAD's title is the open file, so process matching matters.
        self.assertTrue(ezcad.is_ezcad_window("job.ezd", r"C:\EZCAD\EzCad2.exe"))

    def test_other_windows_do_not_match(self) -> None:
        self.assertFalse(ezcad.is_ezcad_window("Notepad", r"C:\Windows\notepad.exe"))


class ExeLookupTests(unittest.TestCase):
    def test_saved_exe_wins(self) -> None:
        with mock.patch.object(os.path, "isfile", return_value=True):
            self.assertEqual(ezcad.find_ezcad_exe(r"C:\saved\EzCad2.exe"), r"C:\saved\EzCad2.exe")

    def test_default_path_used_when_saved_missing(self) -> None:
        with mock.patch.object(os.path, "isfile", return_value=False):
            self.assertEqual(ezcad.find_ezcad_exe(r"C:\gone\EzCad2.exe"), "")

    def test_default_path_found(self) -> None:
        real = os.path.isfile(ezcad.DEFAULT_EZCAD_EXE)
        with mock.patch.object(os.path, "isfile", return_value=True):
            self.assertEqual(ezcad.find_ezcad_exe(""), ezcad.DEFAULT_EZCAD_EXE)
        if real:
            self.assertTrue(os.path.isfile(ezcad.DEFAULT_EZCAD_EXE))


class SequenceTests(unittest.TestCase):
    def _run(self, ensure, focus_ok=True, send_result=(True, "sent")):
        calls = []

        def press_key(vk):
            calls.append(("key", vk))

        def sleep(seconds):
            calls.append(("sleep", seconds))

        def send_data(hwnd):
            calls.append(("send", hwnd))
            return send_result

        ok, detail = ezcad.perform_test_data_sequence(
            ensure_window=ensure,
            focus=lambda hwnd: focus_ok,
            press_key=press_key,
            sleep=sleep,
            send_data=send_data,
        )
        return ok, detail, calls

    def test_f1_gap_f2_two_seconds_then_send(self) -> None:
        ok, detail, calls = self._run(lambda: 42)
        self.assertTrue(ok)
        self.assertEqual(detail, "sent")
        self.assertEqual(
            calls,
            [
                ("key", ezcad.VK_F1),
                ("sleep", ezcad.KEY_GAP_S),
                ("key", ezcad.VK_F2),
                ("sleep", 2.0),
                ("send", 42),
            ],
        )
        self.assertEqual(ezcad.AFTER_F2_DELAY_S, 2.0)

    def test_missing_window_sends_nothing(self) -> None:
        ok, detail, calls = self._run(lambda: None)
        self.assertFalse(ok)
        self.assertIn("not open", detail)
        self.assertEqual(calls, [])

    def test_unfocusable_window_sends_no_keys(self) -> None:
        ok, detail, calls = self._run(lambda: 7, focus_ok=False)
        self.assertFalse(ok)
        self.assertEqual(calls, [])

    def test_failed_send_result_is_propagated(self) -> None:
        ok, detail, calls = self._run(lambda: 9, send_result=(False, "laser refused"))
        self.assertFalse(ok)
        self.assertEqual(detail, "laser refused")
        self.assertEqual(calls[-1], ("send", 9))


if __name__ == "__main__":
    unittest.main()
