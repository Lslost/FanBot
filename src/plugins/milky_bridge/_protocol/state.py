from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import time

from .action_types import Json


@dataclass
class ProtocolState:
    """Mutable conversion state owned by one Milky account."""

    private_files: OrderedDict[str, Json] = field(default_factory=OrderedDict)
    received: int = 0
    sent: int = 0
    last_message_time: int = 0
    startup_time: float = field(default_factory=time)


protocol_state: ContextVar[ProtocolState] = ContextVar("milky_protocol_state")
