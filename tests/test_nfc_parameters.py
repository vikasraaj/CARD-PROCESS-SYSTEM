import unittest

from app.nfc_parameters import apply_nfc_settings


class FakeNfcClient:
    def __init__(self, status: int) -> None:
        self.status = status
        self.calls: list[str] = []

    def get_auto_inventory_status(self) -> bytes:
        self.calls.append("get_status")
        return bytes([self.status])

    def disable_auto_inventory(self) -> None:
        self.calls.append("disable_all")
        self.status = 0

    def enable_15693_auto_inventory(self) -> None:
        self.calls.append("enable_15693")
        self.status |= 0x01

    def enable_14443_auto_inventory(self) -> None:
        self.calls.append("enable_14443")
        self.status |= 0x02


class ApplyNfcSettingsTests(unittest.TestCase):
    def test_disabling_one_protocol_preserves_the_other(self) -> None:
        client = FakeNfcClient(status=0x03)

        errors = apply_nfc_settings({"auto_15693": False}, client)

        self.assertEqual(errors, {})
        self.assertEqual(client.status, 0x02)
        self.assertEqual(
            client.calls,
            ["get_status", "disable_all", "enable_14443"],
        )

    def test_unknown_status_does_not_change_reader_state(self) -> None:
        client = FakeNfcClient(status=0x04)

        errors = apply_nfc_settings({"auto_15693": False}, client)

        self.assertIn("auto_inventory", errors)
        self.assertEqual(client.status, 0x04)
        self.assertEqual(client.calls, ["get_status"])


if __name__ == "__main__":
    unittest.main()
