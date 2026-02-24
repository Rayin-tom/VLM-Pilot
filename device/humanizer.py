"""Humanizer - randomize operations to mimic human behavior."""

import asyncio
import random
from typing import Tuple


class Humanizer:
    """Simulates human-like operation randomization."""

    def __init__(
        self,
        offset_range: Tuple[int, int] = (5, 15),
        delay_mean: float = 0.8,
        delay_std: float = 0.4,
        delay_min: float = 0.2,
        delay_max: float = 2.0,
    ):
        self.offset_min, self.offset_max = offset_range
        self.delay_mean = delay_mean
        self.delay_std = delay_std
        self.delay_min = delay_min
        self.delay_max = delay_max

    def randomize_coordinates(self, x: int, y: int) -> Tuple[int, int]:
        """Add Gaussian random offset to coordinates."""
        offset_range = random.randint(self.offset_min, self.offset_max)
        sigma = offset_range / 3.0
        dx = int(random.gauss(0, sigma))
        dy = int(random.gauss(0, sigma))
        # Clamp offsets
        dx = max(-offset_range, min(dx, offset_range))
        dy = max(-offset_range, min(dy, offset_range))
        return (x + dx, y + dy)

    async def random_delay(self) -> None:
        """Wait a random human-like delay (Gaussian distribution)."""
        delay = random.gauss(self.delay_mean, self.delay_std)
        delay = max(self.delay_min, min(delay, self.delay_max))
        await asyncio.sleep(delay)
