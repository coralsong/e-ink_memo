import unittest

from einkd.display import release_inky


class FakeLines:
    released = False

    def release(self):
        self.released = True


class FakeSpi:
    closed = False

    def close(self):
        self.closed = True


class FakeInky:
    def __init__(self):
        self._gpio = FakeLines()
        self._spi_bus = FakeSpi()
        self._gpio_setup = True


class ReleaseInkyTest(unittest.TestCase):
    def test_frees_gpio_and_spi_so_the_next_show_reclaims_them(self):
        inky = FakeInky()
        lines, spi = inky._gpio, inky._spi_bus
        release_inky(inky)
        self.assertTrue(lines.released)
        self.assertTrue(spi.closed)
        self.assertIsNone(inky._gpio)
        self.assertFalse(inky._gpio_setup)

    def test_tolerates_a_display_that_never_refreshed(self):
        release_inky(object())
