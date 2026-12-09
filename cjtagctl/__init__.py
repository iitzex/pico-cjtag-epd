# SPDX-License-Identifier: MIT
"""Host side of cjtagctl.

The firmware is a thin cJTAG timing engine; the host owns the TAP.7 logic.
The implementation is split into focused modules and re-exported here so that
``import cjtagctl`` / ``from cjtagctl import ...`` keeps working.

Typical use:

    python3 -m cjtagctl --port /dev/tty.usbmodem1101 --idcode

Wiring:
    Pico GP28 -> target TCKC
    Pico GP29 <-> target TMSC
    Pico GND  -> target GND
    (target IO must be 3.3 V, or level shift TMSC/TCKC both ways)
"""

from __future__ import annotations

from .bits import *  # noqa: F401,F403
from .bringup import *  # noqa: F401,F403
from .cli import main  # noqa: F401
from .core import *  # noqa: F401,F403
from .flash import *  # noqa: F401,F403
from .gpio import *  # noqa: F401,F403
from .image import *  # noqa: F401,F403
from .link import *  # noqa: F401,F403
from .mem import *  # noqa: F401,F403
from .route import *  # noqa: F401,F403
from .sram import *  # noqa: F401,F403
from .sram_bin import *  # noqa: F401,F403
from .tap import *  # noqa: F401,F403
