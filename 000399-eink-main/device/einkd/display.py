"""E-ink rendering and display drivers."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import os
from pathlib import Path
from typing import Iterator, Optional, Tuple, Union

from PIL import Image, ImageDraw, ImageFont

from .screens import Screen, build_screen

log = logging.getLogger(__name__)

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans{}.ttf",
    "/Library/Fonts/Arial{}.ttf",
    "/System/Library/Fonts/Supplemental/Arial{}.ttf",
]


def _font(size: int, bold: bool = False):
    for pattern in FONT_PATHS:
        for suffix in (("-Bold", " Bold") if bold else ("",)):
            try:
                return ImageFont.truetype(pattern.format(suffix), size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int):
    words, lines, cur = text.split(), [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def _qr_image(data: str, max_px: int) -> Image.Image:
    import qrcode

    qr = qrcode.QRCode(border=1, error_correction=qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(data)
    qr.make(fit=True)
    modules = qr.modules_count + 2
    box = max(1, max_px // modules)
    qr.box_size = box
    return qr.make_image(fill_color="black", back_color="white").get_image().convert("1")


def render(screen: Screen, size: Tuple[int, int]) -> Image.Image:
    """Everything centred: a big QR code (if any), then the title, then any lines."""
    w, h = size
    img = Image.new("1", (w, h), 1)
    draw = ImageDraw.Draw(img)
    pad = max(4, h // 25)
    title_size = max(14, h // (9 if screen.qr else 6))
    body_size = max(10, h // 16)
    tf, bf = _font(title_size, bold=True), _font(body_size)
    title = _wrap(draw, screen.title, tf, w - 2 * pad)
    body = [ln for line in screen.lines for ln in _wrap(draw, line, bf, w - 2 * pad)]
    text_h = len(title) * int(title_size * 1.2) + len(body) * int(body_size * 1.3)

    qr_img = None
    if screen.qr:
        qr_max = min(w - 2 * pad, h - 3 * pad - text_h)
        qr_img = _qr_image(screen.qr, qr_max)
    block_h = text_h + (qr_img.height + pad if qr_img else 0)
    y = max(pad, (h - block_h) // 2)
    if qr_img:
        img.paste(qr_img, ((w - qr_img.width) // 2, y))
        y += qr_img.height + pad
    for line, font, step in [(t, tf, int(title_size * 1.2)) for t in title] + [(b, bf, int(body_size * 1.3)) for b in body]:
        draw.text(((w - draw.textlength(line, font=font)) / 2, y), line, font=font, fill=0)
        y += step
    return img


class NullDriver:
    size = (250, 122)

    def show(self, img: Image.Image) -> None:
        pass


class PngDriver:
    """Writes the screen to a PNG (for development); also served at /dev/screen.png."""

    def __init__(self, path: str, size=(600, 400)):  # Inky Impression 4.0" resolution
        self.path = Path(path)
        self.size = size

    def show(self, img: Image.Image) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        img.save(self.path)


class WaveshareDriver:
    """Waveshare e-Paper HAT via the `waveshare_epd` package, e.g. module "epd2in13_V4"."""

    def __init__(self, module: str):
        mod = importlib.import_module(f"waveshare_epd.{module}")
        self.epd = mod.EPD()
        self.size = (max(self.epd.width, self.epd.height), min(self.epd.width, self.epd.height))

    def show(self, img: Image.Image) -> None:
        epd = self.epd
        try:
            epd.init()
        except TypeError:
            epd.init(getattr(epd, "FULL_UPDATE", 0))
        epd.display(epd.getbuffer(img))
        epd.sleep()


def release_inky(display):
    """Free the panel's GPIO lines and SPI device after a refresh.

    Inky claims them on the first show() and otherwise keeps them until the process
    exits, which locks the other program (einkd or eink-frame.py) out of the panel.
    The next show() claims them again.
    """
    gpio = getattr(display, "_gpio", None)
    if gpio is not None:
        try:
            gpio.release()
        except Exception:
            pass
        display._gpio = None
    spi = getattr(display, "_spi_bus", None)
    if spi is not None:
        try:
            spi.close()
        except Exception:
            pass
    if hasattr(display, "_gpio_setup"):
        display._gpio_setup = False


class InkyDriver:
    """Pimoroni Inky (pHAT, wHAT, Impression / Spectra 6), detected from its EEPROM."""

    def __init__(self, saturation: float = 0.5):
        from inky.auto import auto

        self.inky = auto()
        self.size = tuple(self.inky.resolution)
        self.saturation = saturation

    def show(self, img: Image.Image) -> None:
        img = img.convert("RGB")
        try:
            try:
                self.inky.set_image(img, saturation=self.saturation)  # colour panels
            except TypeError:
                self.inky.set_image(img)  # mono/red/yellow pHAT and wHAT
            self.inky.show()  # blocks until the refresh finishes (~30 s on Spectra 6)
        finally:
            release_inky(self.inky)  # let eink-frame.py drive the panel afterwards


def make_driver(spec: str, saturation: float = 0.5):
    kind, _, arg = spec.partition(":")
    if kind == "none":
        return NullDriver()
    if kind == "png":
        return PngDriver(arg or "screen.png")
    if kind == "waveshare":
        return WaveshareDriver(arg or "epd2in13_V4")
    if kind == "inky":
        return InkyDriver(saturation)
    raise ValueError(f"unknown display.driver {spec!r}")


class PanelGuard:
    """Shares the panel with scripts/eink-frame.py.

    While the hold file exists einkd owns the panel and eink-frame.py doesn't draw;
    when it disappears eink-frame.py redraws the newest post. Both programs flock()
    the lock file around a refresh so they never drive the panel at the same time.
    Empty paths disable this (development).
    """

    def __init__(self, hold_file: str, lock_file: str):
        self._hold = Path(hold_file) if hold_file else None
        self._lock = Path(lock_file) if lock_file else None

    def _prepare(self, path: Path) -> bool:
        try:
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            return True
        except OSError as e:
            log.debug("panel guard disabled for %s: %s", path, e)
            return False

    def hold(self) -> None:
        if self._hold and self._prepare(self._hold):
            self._hold.touch()

    def release(self) -> None:
        if self._hold and self._hold.exists():
            self._hold.unlink()
            log.info("released the panel to eink-frame")

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        if not self._lock or not self._prepare(self._lock):
            yield
            return
        import fcntl

        fd = os.open(str(self._lock), os.O_RDWR | os.O_CREAT, 0o666)
        try:
            os.fchmod(fd, 0o666)  # eink-frame.py runs as a normal user
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


_RELEASE = object()


class DisplayManager:
    def __init__(self, driver, rotate: int = 0, show_idle: bool = False, guard: Optional[PanelGuard] = None):
        self._driver = driver
        self._rotate = rotate % 360
        self._show_idle = show_idle
        self._guard = guard or PanelGuard("", "")
        self._last_key: Optional[tuple] = None
        self._held = False
        self._pending: Union[Screen, object, None] = None
        self._task: Optional[asyncio.Task] = None
        self.last_image: Optional[Image.Image] = None

    def on_status(self, status: dict) -> None:
        screen = build_screen(status, self._show_idle)
        if screen is None:
            if not self._held:
                return
            # Nothing to show: hand the panel back (the frame app may draw over us).
            self._held = False
            self._last_key = None
            self._enqueue(_RELEASE)
            return
        if screen.key() == self._last_key:
            return
        self._last_key = screen.key()
        self._held = True
        self._enqueue(screen)

    def _enqueue(self, item) -> None:
        self._pending = item
        if self._task is None or self._task.done():
            self._task = asyncio.ensure_future(self._drain())

    async def _drain(self) -> None:
        # E-ink refreshes take seconds; always act on only the newest request.
        while self._pending is not None:
            item, self._pending = self._pending, None
            if item is _RELEASE:
                self._guard.release()
                continue
            self._guard.hold()
            size = self._driver.size
            if self._rotate in (90, 270):
                size = (size[1], size[0])
            img = render(item, size)
            if self._rotate:
                img = img.rotate(self._rotate, expand=True)
            self.last_image = img
            try:
                await asyncio.to_thread(self._show_locked, img)
            except Exception:
                log.exception("display update failed")

    def _show_locked(self, img: Image.Image) -> None:
        with self._guard.locked():
            self._driver.show(img)

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            await self._task
        self._guard.release()
