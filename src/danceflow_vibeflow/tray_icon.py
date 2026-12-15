"""Pre-rendered Bass Ben animation, scheduled at 60 Hz without GIF timing."""
from importlib.resources import files
from io import BytesIO
import time
from PIL import Image

FPS = 60
FRAME_COUNT = 90
NANO = 1_000_000_000
SIZES = (16, 24, 32, 64)


def frame_index(elapsed_ns):
    return max(0, elapsed_ns) * FPS // NANO % FRAME_COUNT


def next_delay_ms(elapsed_ns):
    tick = max(0, elapsed_ns) * FPS // NANO + 1
    deadline = (tick * NANO + FPS - 1) // FPS
    return max(1, (deadline - elapsed_ns + 999_999) // 1_000_000)


def load_frames(size):
    path = files(__package__).joinpath('tray_assets', f'BassBen-fast-{size}px.png')
    with Image.open(BytesIO(path.read_bytes())) as image:
        if image.n_frames != FRAME_COUNT or image.size != (size, size):
            raise ValueError('Invalid tray animation asset')
        for index in range(FRAME_COUNT):
            image.seek(index)
            yield image.convert('RGBA')


def make_icons():
    from PySide6.QtGui import QIcon, QImage, QPixmap
    icons = [QIcon() for _ in range(FRAME_COUNT)]
    for size in SIZES:
        for index, image in enumerate(load_frames(size)):
            pixels = image.tobytes()
            qimage = QImage(pixels, size, size, size * 4, QImage.Format.Format_RGBA8888).copy()
            icons[index].addPixmap(QPixmap.fromImage(qimage))
    return icons


class TrayDance:
    def __init__(self, tray, parent, icons, *, enabled=True, clock=time.monotonic_ns):
        from PySide6.QtCore import QTimer, Qt
        self.tray, self.icons, self.enabled, self.clock = tray, icons, enabled, clock
        self.started = self.until = None
        self.current = None
        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    def notify(self):
        if not self.enabled:
            return
        now = self.clock()
        if self.started is None:
            self.started = now
            self.until = now
        # Finish on a full cycle boundary; bursts extend, never restart.
        elapsed = now - self.started
        cycles = elapsed * FPS // (FRAME_COUNT * NANO) + 1
        self.until = self.started + (cycles * FRAME_COUNT * NANO + FPS - 1) // FPS
        if not self.timer.isActive():
            self.tick()

    def tick(self):
        if self.started is None:
            return
        now = self.clock()
        if now >= self.until:
            self.stop()
            return
        elapsed = now - self.started
        index = frame_index(elapsed)
        if index != self.current:
            self.tray.setIcon(self.icons[index])
            self.current = index
        self.timer.start(next_delay_ms(elapsed))

    def stop(self):
        self.timer.stop()
        self.started = self.until = self.current = None
        self.tray.setIcon(self.icons[0])

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        if not self.enabled:
            self.stop()
