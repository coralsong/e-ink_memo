#!/usr/bin/env python3
"""Show the newest posted drawing on the Inky Impression.

Live mode (needs the `convex` package): keeps one websocket subscription to the
Convex query `posts:latest`, so a new post is noticed within about a second.
Convex sends a message only when the latest post changes, so this costs almost
nothing in function calls or data. A slow HTTP check (default every 10 minutes)
runs as a safety net in case the websocket silently stalls.

Without the `convex` package it polls over HTTP instead (default every 60
seconds), using conditional requests that return an empty 304 until something
new is posted.

The PNG (roughly 20-100 KB) is downloaded only for a new post. The ID of the
image on the panel is saved, so restarts don't re-download or re-refresh it.

Wi-Fi setup (device/einkd) shares the panel: while /run/einkd/hold exists it is
showing setup screens, so this program doesn't draw. When the file goes away the
newest post is drawn again. Both programs flock() /run/einkd/panel.lock around a
refresh.
"""
import argparse
import contextlib
import fcntl
import http.client
import io
import json
import logging
import os
import signal
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from PIL import Image

DEFAULT_URL = 'https://canny-marten-581.convex.site'
DEFAULT_STATE = Path.home() / '.local/state/eink-frame/state.json'
DEFAULT_HOLD = Path('/run/einkd/hold')
HOLD_POLL = 5  # seconds between checks for the hold file
DEFAULT_LOCK = Path('/run/einkd/panel.lock')
MAX_BACKOFF = 15 * 60
TIMEOUT = 30

log = logging.getLogger('eink-frame')


class Server:
    """HTTP access to /latest and /image, on one kept-alive connection."""

    def __init__(self, base_url):
        parts = urllib.parse.urlsplit(base_url.rstrip('/'))
        if parts.scheme not in ('https', 'http') or not parts.hostname:
            raise ValueError(f'Bad URL: {base_url}')
        self.scheme, self.host, self.port = parts.scheme, parts.hostname, parts.port
        self.prefix = parts.path
        self.conn = None

    def get(self, path, headers=None):
        """Return (status, response, body). Retries once on a fresh connection if the old one went stale."""
        for attempt in (1, 2):
            if self.conn is None:
                cls = http.client.HTTPSConnection if self.scheme == 'https' else http.client.HTTPConnection
                self.conn = cls(self.host, self.port, timeout=TIMEOUT)
            try:
                self.conn.request('GET', self.prefix + path, headers={'User-Agent': 'eink-frame/2', **(headers or {})})
                res = self.conn.getresponse()
                body = res.read()
                if res.getheader('Connection', '').lower() == 'close':
                    self.close()
                return res.status, res, body
            except (http.client.HTTPException, OSError):
                self.close()
                if attempt == 2:
                    raise
        raise AssertionError('unreachable')

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def latest_id(self, etag):
        """Return (post id or None, etag). With a matching etag the server sends an empty 304."""
        status, res, body = self.get('/latest', {'If-None-Match': etag} if etag else {})
        if status == 304:
            return None, etag
        if status == 204:
            return None, None
        if status != 200:
            raise RuntimeError(f'/latest returned HTTP {status}')
        return json.loads(body)['id'], res.getheader('ETag')

    def image(self, post_id):
        status, _, png = self.get('/image?' + urllib.parse.urlencode({'id': post_id}))
        if status != 200:
            raise RuntimeError(f'/image returned HTTP {status}')
        return png


class Latest:
    """The newest post ID heard from any source, and a wake-up for the main loop."""

    def __init__(self):
        self.lock = threading.Lock()
        self.changed = threading.Event()
        self.id = None

    def set(self, post_id):
        with self.lock:
            if post_id and post_id != self.id:
                self.id = post_id
                self.changed.set()

    def get(self):
        with self.lock:
            return self.id


def subscribe_forever(convex_url, latest):
    """Feed `latest` from a Convex subscription (run in its own thread).

    Uses the client's async iterator: its blocking iterator holds the GIL while it
    waits, which would freeze the main thread. The client reconnects on its own;
    this restarts the subscription if it errors.
    """
    import asyncio
    from convex import ConvexClient

    async def listen():
        client = ConvexClient(convex_url)
        log.info('Live updates: subscribed to %s', convex_url)
        async for value in client.subscribe('posts:latest'):
            if value:
                latest.set(value['id'])

    failures = 0
    while True:
        started = time.monotonic()
        try:
            asyncio.run(listen())
        except Exception as exc:
            log.warning('Live updates dropped: %s', exc)
        failures = 0 if time.monotonic() - started > 300 else failures + 1
        time.sleep(min(5 * 2 ** min(failures, 8), MAX_BACKOFF))


def load_state(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def fit(image, size):
    """Scale to fit the panel on white, keeping the aspect ratio. A no-op for posts (already 600x400)."""
    image = image.convert('RGBA')
    background = Image.new('RGBA', image.size, 'white')
    image = Image.alpha_composite(background, image).convert('RGB')
    if image.size == size:
        return image
    image.thumbnail(size, Image.Resampling.LANCZOS)
    canvas = Image.new('RGB', size, 'white')
    canvas.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
    return canvas


@contextlib.contextmanager
def panel_lock(path):
    """Exclusive use of the panel while refreshing. einkd creates the lock file; without it, no locking."""
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def release_inky(display):
    """Free the panel's GPIO lines and SPI device after a refresh.

    Inky claims them on the first show() and otherwise keeps them until the process
    exits, which locks the other program (einkd or eink-frame.py) out of the panel.
    The next show() claims them again.
    """
    gpio = getattr(display, '_gpio', None)
    if gpio is not None:
        try:
            gpio.release()
        except Exception:
            pass
        display._gpio = None
    spi = getattr(display, '_spi_bus', None)
    if spi is not None:
        try:
            spi.close()
        except Exception:
            pass
    if hasattr(display, '_gpio_setup'):
        display._gpio_setup = False


class Panel:
    def __init__(self, saturation, dry_run_path, lock_path=DEFAULT_LOCK):
        self.saturation = saturation
        self.dry_run_path = dry_run_path
        self.lock_path = lock_path
        if dry_run_path:
            self.display, self.size = None, (600, 400)
        else:
            from inky.auto import auto
            self.display = auto()
            self.size = tuple(self.display.resolution)
        log.info('Panel: %s, %dx%d', 'dry run' if dry_run_path else type(self.display).__name__, *self.size)

    def show(self, png_bytes):
        image = fit(Image.open(io.BytesIO(png_bytes)), self.size)
        if self.dry_run_path:
            image.save(self.dry_run_path)
            log.info('Dry run: wrote %s', self.dry_run_path)
            return
        with panel_lock(self.lock_path):
            try:
                self.display.set_image(image, saturation=self.saturation)
                self.display.show()  # Blocks until the panel finishes refreshing.
            finally:
                release_inky(self.display)


def live_updates_available():
    try:
        import convex  # noqa: F401
        return True
    except ImportError:
        return False


def main():
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--url', default=env('EINK_URL', DEFAULT_URL), help='Convex HTTP actions URL (*.convex.site)')
    parser.add_argument('--convex-url', default=env('EINK_CONVEX_URL'), help='Convex client URL (*.convex.cloud); derived from --url by default')
    parser.add_argument('--interval', type=float, default=float(env('EINK_INTERVAL', 60)), help='seconds between HTTP checks without live updates (default 60)')
    parser.add_argument('--fallback-interval', type=float, default=float(env('EINK_FALLBACK_INTERVAL', 600)), help='seconds between safety-net HTTP checks with live updates (default 600)')
    parser.add_argument('--no-live', action='store_true', help='poll over HTTP only')
    parser.add_argument('--saturation', type=float, default=0.5, help='Inky colour saturation, 0-1 (default 0.5)')
    parser.add_argument('--state', type=Path, default=DEFAULT_STATE, help='where the shown image ID is remembered')
    parser.add_argument('--once', action='store_true', help='check once over HTTP and exit')
    parser.add_argument('--dry-run', metavar='PNG', help='save the image to this file instead of using the panel')
    parser.add_argument('--hold-file', type=Path, default=Path(env('EINK_HOLD_FILE', DEFAULT_HOLD)), help='while this exists, Wi-Fi setup owns the panel')
    parser.add_argument('--lock-file', type=Path, default=Path(env('EINK_LOCK_FILE', DEFAULT_LOCK)), help='flock()ed around panel refreshes')
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stdout)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    server = Server(args.url)
    panel = Panel(args.saturation, args.dry_run, args.lock_file)
    state = load_state(args.state)
    latest = Latest()

    live = not (args.no_live or args.once) and live_updates_available()
    if live:
        convex_url = args.convex_url or args.url.rstrip('/').replace('.convex.site', '.convex.cloud')
        threading.Thread(target=subscribe_forever, args=(convex_url, latest), daemon=True).start()
    elif not (args.no_live or args.once):
        log.info('The convex package is not installed; polling over HTTP instead')
    check_every = args.fallback_interval if live else args.interval
    log.info('On panel: %s. HTTP check every %gs.', state.get('id', 'nothing yet'), check_every)

    failures = 0
    next_check = 0.0
    redraw = False  # set after Wi-Fi setup drew over the post
    while True:
        if args.hold_file.exists() and not args.dry_run:
            if not redraw:
                log.info('Wi-Fi setup is using the panel; waiting')
            redraw = True
            if args.once:
                return 0
            time.sleep(5)
            continue
        try:
            if time.monotonic() >= next_check:
                post_id, state['etag'] = server.latest_id(state.get('etag'))
                latest.set(post_id or state.get('id'))
                next_check = time.monotonic() + check_every
            wanted = latest.get()
            latest.changed.clear()
            if wanted and (wanted != state.get('id') or redraw):
                png = server.image(wanted)
                log.info('%s image %s (%d bytes); refreshing panel', 'Redrawing' if redraw else 'New', wanted, len(png))
                panel.show(png)
                state.update(id=wanted, shown_at=int(time.time()))
                save_state(args.state, state)
            redraw = redraw and not wanted
            failures = 0
        except Exception as exc:  # Keep running through network blips and server hiccups.
            failures += 1
            server.close()
            log.warning('Update failed (%d in a row): %s', failures, exc)
            if args.once:
                return 1
            next_check = time.monotonic() + min(check_every, args.interval) * 2 ** min(failures, 10)
            next_check = min(next_check, time.monotonic() + max(MAX_BACKOFF, check_every))
        if args.once:
            return 0
        # Sleep until the next HTTP check, or wake as soon as live updates report a new post.
        # Wake at least every HOLD_POLL seconds so Wi-Fi setup taking the panel is noticed
        # (and the post is redrawn once setup lets go).
        latest.changed.wait(min(HOLD_POLL, max(0.0, next_check - time.monotonic())))


if __name__ == '__main__':
    sys.exit(main())
