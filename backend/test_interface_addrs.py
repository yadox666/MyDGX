import socket
import unittest

from backend.interface_addrs import getifaddrs_available, install_psutil_guard, net_if_addrs


class InterfaceAddressTests(unittest.TestCase):
    def test_net_if_addrs_never_aborts_when_enumeration_is_blocked(self) -> None:
        addresses = net_if_addrs()
        self.assertIsInstance(addresses, dict)
        for name, items in addresses.items():
            self.assertTrue(name)
            for item in items:
                self.assertIn(item.family, {socket.AF_INET, socket.AF_INET6})
                self.assertTrue(item.address)

    def test_psutil_net_if_addrs_guard_never_aborts(self) -> None:
        install_psutil_guard()
        import psutil

        addresses = psutil.net_if_addrs()
        self.assertIsInstance(addresses, dict)
        if not getifaddrs_available():
            self.assertEqual(addresses, {})
            self.assertEqual(net_if_addrs(), {})
            return
        expected = {
            (name, item.family, item.address)
            for name, items in addresses.items()
            for item in items
            if item.family in {socket.AF_INET, socket.AF_INET6} and item.address
        }
        actual = {
            (name, item.family, item.address)
            for name, items in net_if_addrs().items()
            for item in items
        }
        self.assertEqual(actual, expected)
