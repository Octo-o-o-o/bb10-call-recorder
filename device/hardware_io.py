"""BB10 hardware button (mute key) and breathing LED PPS helpers (Python 3.2+).

Verified against BB10 10.3.3.3216 libbps.so.3 and BB10 NDK <bps/led.h>, <bps/button.h>:
  - Side Mute / Play-Pause key PPS delta stream: /pps/system/buttons/status?delta
    Attribute: bid_playpause -> b_down | b_up
  - Notification LED PPS control: /pps/services/led/control?wait
    Start:  msg::requestLED\\ndat:json:{"blinkCount":0,"color":"cyan","id":"bb10_call_recorder"}\\n
    Cancel: msg::cancelLED\\ndat:json:{"id":"bb10_call_recorder"}\\n
  - Hardware LED supports 7 discrete RGB combinations; soft cyan ("cyan") avoids
    conflicts with red notifications, yellow/green charging & VoLTE, and blue Bluetooth.
"""
import errno
import json
import os
import re
import select
import time

BUTTONS_PPS_PATH = '/pps/system/buttons/status?delta'
LED_CONTROL_PPS_PATH = '/pps/services/led/control?wait'
LED_REQUEST_ID = 'bb10_call_recorder'
LED_RECORDING_COLOR = 'cyan'
MUTE_BUTTON_KEY = 'bid_playpause'

DOUBLE_PRESS_MIN_SEC = 0.05
DOUBLE_PRESS_MAX_SEC = 0.65
DOUBLE_PRESS_COOLDOWN_SEC = 0.40


def parse_button_events(raw):
    """Parse a BB10 /pps/system/buttons/status?delta payload into (key, state) pairs."""
    if isinstance(raw, bytes):
        text = raw.decode('utf-8', 'replace')
    else:
        text = str(raw or '')
    events = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('@'):
            continue
        line = re.sub(r'^\[[^\]]*\]', '', line)
        if ':' not in line:
            continue
        key, rest = line.split(':', 1)
        if ':' in rest:
            _, val = rest.split(':', 1)
        else:
            val = rest
        key = key.strip()
        val = val.strip()
        if key and val:
            events.append((key, val))
    return events


def encode_led_request(request_id=LED_REQUEST_ID, color=LED_RECORDING_COLOR, blink_count=0):
    """Encode a PPS requestLED command matching libbps.so.3 led_request_color/rgb."""
    payload = json.dumps(
        {'id': str(request_id), 'color': str(color), 'blinkCount': int(blink_count)},
        ensure_ascii=True,
        separators=(',', ':'),
        sort_keys=True,
    )
    return ('msg::requestLED\ndat:json:' + payload + '\n').encode('ascii')


def encode_led_cancel(request_id=LED_REQUEST_ID):
    """Encode a PPS cancelLED command matching libbps.so.3 led_cancel."""
    payload = json.dumps(
        {'id': str(request_id)},
        ensure_ascii=True,
        separators=(',', ':'),
        sort_keys=True,
    )
    return ('msg::cancelLED\ndat:json:' + payload + '\n').encode('ascii')


class MuteDoublePressDetector(object):
    """Detect intentional double-presses of the BB10 side Mute (bid_playpause) key."""

    def __init__(self, min_sec=DOUBLE_PRESS_MIN_SEC, max_sec=DOUBLE_PRESS_MAX_SEC,
                 cooldown_sec=DOUBLE_PRESS_COOLDOWN_SEC):
        self.min_sec = float(min_sec)
        self.max_sec = float(max_sec)
        self.cooldown_sec = float(cooldown_sec)
        self._pressed = False
        self._last_down_at = None
        self._cooldown_until = 0.0

    def reset(self):
        self._last_down_at = None

    def feed_state(self, state, now=None):
        ts = time.time() if now is None else float(now)
        if state == 'b_up':
            self._pressed = False
            return False
        if state != 'b_down':
            return False
        if self._pressed:
            return False
        self._pressed = True
        if ts < self._cooldown_until:
            return False
        if self._last_down_at is not None:
            delta = ts - self._last_down_at
            if self.min_sec <= delta <= self.max_sec:
                self._last_down_at = None
                self._cooldown_until = ts + self.cooldown_sec
                return True
        self._last_down_at = ts
        return False

    def feed_raw(self, raw, now=None):
        triggered = False
        for key, state in parse_button_events(raw):
            if key == MUTE_BUTTON_KEY:
                if self.feed_state(state, now=now):
                    triggered = True
        return triggered


class ButtonMonitor(object):
    """Non-blocking PPS reader for BB10 physical side Mute key double-presses."""

    def __init__(self, pps_path=BUTTONS_PPS_PATH):
        self.pps_path = pps_path
        self.detector = MuteDoublePressDetector()
        self._fd = None
        self._last_open_attempt = 0.0

    def _ensure_open(self):
        if self._fd is not None:
            return True
        now = time.time()
        if (now - self._last_open_attempt) < 5.0:
            return False
        self._last_open_attempt = now
        try:
            flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)
            fd = os.open(self.pps_path, flags)
        except OSError:
            return False
        self._fd = fd
        # Drain initial PPS snapshot so current button states do not trigger events.
        try:
            os.read(self._fd, 4096)
        except OSError:
            pass
        return True

    def reset(self):
        self.detector.reset()

    def poll(self, now=None):
        if not self._ensure_open():
            return False
        triggered = False
        for _ in range(8):
            try:
                chunk = os.read(self._fd, 4096)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                    break
                self.close()
                break
            if not chunk:
                break
            if self.detector.feed_raw(chunk, now=now):
                triggered = True
        return triggered

    def wait_or_sleep(self, timeout):
        """Wait up to timeout seconds, waking immediately on button PPS events."""
        deadline = time.time() + float(timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return False
            if not self._ensure_open():
                time.sleep(remaining)
                return False
            try:
                ready, _, _ = select.select([self._fd], [], [], remaining)
            except Exception:
                time.sleep(remaining)
                return False
            if ready:
                if self.poll():
                    return True
            else:
                return False

    def close(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


class RecordingLedController(object):
    """Controls the BB10 notification LED via /pps/services/led/control?wait."""

    def __init__(self, pps_path=LED_CONTROL_PPS_PATH, request_id=LED_REQUEST_ID,
                 color=LED_RECORDING_COLOR):
        self.pps_path = pps_path
        self.request_id = request_id
        self.default_color = color
        self._fd = None
        self._active = False
        self._active_color = None

    def _open_fd(self):
        if self._fd is not None:
            return self._fd
        nonblock = getattr(os, 'O_NONBLOCK', 0)
        for flags in (os.O_RDWR | nonblock, os.O_WRONLY | nonblock):
            try:
                self._fd = os.open(self.pps_path, flags)
                return self._fd
            except OSError:
                continue
        return None

    def _write_all(self, data):
        fd = self._open_fd()
        if fd is None:
            return False
        try:
            os.write(fd, data)
            return True
        except OSError:
            self._close_fd()
            return False

    def _close_fd(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def cancel_stale(self):
        """Clear any leftover LED request from an earlier crashed daemon."""
        self._write_all(encode_led_cancel(self.request_id))
        self._close_fd()
        self._active = False
        self._active_color = None

    def set_active(self, active, color=None):
        target_color = self.default_color if color is None else str(color)
        if active:
            if self._active and self._active_color == target_color:
                return True
            ok = self._write_all(encode_led_request(self.request_id, target_color, 0))
            if ok:
                self._active = True
                self._active_color = target_color
            return ok
        if not self._active and self._fd is None:
            return True
        self._write_all(encode_led_cancel(self.request_id))
        self._close_fd()
        self._active = False
        self._active_color = None
        return True

    def close(self):
        self.set_active(False)
        self._close_fd()
