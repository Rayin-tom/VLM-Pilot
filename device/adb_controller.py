"""ADB Controller - device operations via adbutils."""

import asyncio
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import adbutils

# Pattern for valid Android package/activity names
_PACKAGE_RE = re.compile(r'^[a-zA-Z0-9_.]+$')


class ADBController:
    """ADB device operations, async-wrapped via asyncio.to_thread()."""

    def __init__(self, config: dict):
        device_cfg = config.get("device", {})
        self.host: str = device_cfg.get("adb_host", "127.0.0.1")
        self.port: int = device_cfg.get("adb_port", 16384)
        # Resolution auto-detected on connect(); these are just initial defaults
        self.screen_width: int = 0
        self.screen_height: int = 0
        self._device: Optional[adbutils.AdbDevice] = None
        self._address: str = f"{self.host}:{self.port}"

        # Ensure screenshot directory exists
        self._screenshot_dir = Path(config.get("_project_root", ".")) / "data" / "screenshots"
        self._screenshot_dir.mkdir(parents=True, exist_ok=True)

    def _detect_resolution(self) -> None:
        """Auto-detect screen resolution from connected device (sync)."""
        device = self._get_device()
        output = device.shell("wm size")
        # "Physical size: 720x1280" -> take the actual screenshot to determine orientation
        match = re.search(r'(\d+)x(\d+)', output)
        if not match:
            print(f"[ADB] Warning: could not parse 'wm size': {output}")
            return

        # wm size reports portrait (WxH), but screenshot reflects actual orientation
        # Take a quick screenshot to determine real orientation
        img = device.screenshot()
        self.screen_width = img.size[0]
        self.screen_height = img.size[1]
        print(f"[ADB] Screen resolution detected: {self.screen_width}x{self.screen_height}")

    def _get_device(self) -> adbutils.AdbDevice:
        """Get the connected ADB device (sync)."""
        if self._device is None:
            raise RuntimeError("ADB device not connected. Call connect() first.")
        return self._device

    async def shell(self, cmd: str) -> str:
        """Execute a shell command on the device (public async interface)."""
        def _shell():
            device = self._get_device()
            return device.shell(cmd)
        return await asyncio.to_thread(_shell)

    async def connect(self, address: str = None) -> bool:
        """Connect to ADB device."""
        addr = address or self._address

        def _connect():
            try:
                adbutils.adb.connect(addr, timeout=10)
                self._device = adbutils.adb.device(serial=addr)
                self._device.shell("echo ok")
                print(f"[ADB] Connected to {addr}")
                self._detect_resolution()
                return True
            except Exception as e:
                print(f"[ADB] Failed to connect to {addr}: {e}")
                return False

        return await asyncio.to_thread(_connect)

    async def is_connected(self) -> bool:
        """Check if ADB device is responsive."""
        def _check():
            try:
                if self._device is None:
                    return False
                self._device.shell("echo ok")
                return True
            except Exception:
                return False

        return await asyncio.to_thread(_check)

    async def screenshot(self) -> str:
        """Take a screenshot and save to data/screenshots/. Returns file path."""
        def _screenshot():
            device = self._get_device()
            img = device.screenshot()
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            filename = f"screenshot_{timestamp}.png"
            filepath = self._screenshot_dir / filename
            img.save(str(filepath))
            print(f"[ADB] Screenshot saved: {filepath}")
            return str(filepath)

        return await asyncio.to_thread(_screenshot)

    async def tap(self, x: int, y: int) -> bool:
        """Tap at coordinates (clamped to screen bounds)."""
        # Clamp coordinates
        x = max(0, min(x, self.screen_width - 1))
        y = max(0, min(y, self.screen_height - 1))

        def _tap():
            try:
                device = self._get_device()
                device.click(x, y)
                print(f"[ADB] Tap ({x}, {y})")
                return True
            except Exception as e:
                print(f"[ADB] Tap failed: {e}")
                return False

        return await asyncio.to_thread(_tap)

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.5) -> bool:
        """Swipe from (x1,y1) to (x2,y2)."""
        # Clamp coordinates
        x1 = max(0, min(x1, self.screen_width - 1))
        y1 = max(0, min(y1, self.screen_height - 1))
        x2 = max(0, min(x2, self.screen_width - 1))
        y2 = max(0, min(y2, self.screen_height - 1))
        def _swipe():
            try:
                device = self._get_device()
                device.swipe(x1, y1, x2, y2, duration=duration)
                print(f"[ADB] Swipe ({x1},{y1}) -> ({x2},{y2}) duration={int(duration * 1000)}ms")
                return True
            except Exception as e:
                print(f"[ADB] Swipe failed: {e}")
                return False

        return await asyncio.to_thread(_swipe)

    async def input_text(self, text: str) -> bool:
        """Input text via ADB shell (sanitized to prevent injection)."""
        # Sanitize: remove shell metacharacters
        sanitized = re.sub(r"['\";|&`$()\\]", "", text)
        # ADB input text requires %s for spaces
        sanitized = sanitized.replace(" ", "%s")

        def _input():
            try:
                device = self._get_device()
                device.shell(f"input text '{sanitized}'")
                print(f"[ADB] Input text: {sanitized[:30]}...")
                return True
            except Exception as e:
                print(f"[ADB] Input text failed: {e}")
                return False

        return await asyncio.to_thread(_input)

    async def press_back(self) -> bool:
        """Press BACK key."""
        def _back():
            try:
                device = self._get_device()
                device.keyevent("BACK")
                print("[ADB] Press BACK")
                return True
            except Exception as e:
                print(f"[ADB] Press BACK failed: {e}")
                return False

        return await asyncio.to_thread(_back)

    async def press_home(self) -> bool:
        """Press HOME key."""
        def _home():
            try:
                device = self._get_device()
                device.keyevent("HOME")
                print("[ADB] Press HOME")
                return True
            except Exception as e:
                print(f"[ADB] Press HOME failed: {e}")
                return False

        return await asyncio.to_thread(_home)

    async def start_app(self, package: str, activity: str) -> bool:
        """Start an app by package/activity (validated)."""
        if not _PACKAGE_RE.match(package) or not _PACKAGE_RE.match(activity):
            print(f"[ADB] Invalid package/activity name: {package}/{activity}")
            return False

        def _start():
            try:
                device = self._get_device()
                device.shell(f"am start -n {package}/{activity}")
                print(f"[ADB] Start app: {package}/{activity}")
                return True
            except Exception as e:
                print(f"[ADB] Start app failed: {e}")
                return False

        return await asyncio.to_thread(_start)

    async def force_stop(self, package: str) -> bool:
        """Force stop an app (validated)."""
        if not _PACKAGE_RE.match(package):
            print(f"[ADB] Invalid package name: {package}")
            return False

        def _stop():
            try:
                device = self._get_device()
                device.shell(f"am force-stop {package}")
                print(f"[ADB] Force stop: {package}")
                return True
            except Exception as e:
                print(f"[ADB] Force stop failed: {e}")
                return False

        return await asyncio.to_thread(_stop)
