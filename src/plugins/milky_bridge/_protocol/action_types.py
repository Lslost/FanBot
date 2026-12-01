from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

Json = dict[str, Any]
ParamConverter = Callable[[Json], Json]
DataConverter = Callable[..., Any]
RouterResolver = str | Callable[[Json], str]
LocalResponder = Callable[[Json], Any]
MilkyCaller = Callable[[str, Json], Awaitable[Json]]
AsyncResponder = Callable[[Json, MilkyCaller], Awaitable[Any]]
FileUrlResolver = Callable[
    [Literal["group", "friend", "temp"], int, Json], Awaitable[str | None]
]


@dataclass(frozen=True)
class ActionMapping:
    milky_action: RouterResolver
    params: ParamConverter
    data: DataConverter | None = None
    local_response: LocalResponder | None = None
    resolve_file_urls: bool = False
    handler: AsyncResponder | None = None
    data_with_params: bool = False

    def resolve_action(self, params: Json) -> str:
        if callable(self.milky_action):
            return self.milky_action(params)
        return self.milky_action


def field_map(mapping: dict[str, str], defaults: Json | None = None) -> ParamConverter:
    numeric_fields = {
        "user_id",
        "group_id",
        "peer_id",
        "message_seq",
        "duration",
        "count",
        "limit",
    }

    def convert(params: Json) -> Json:
        converted = dict(defaults or {})
        for source, target in mapping.items():
            if source in params and params[source] is not None:
                value = params[source]
                converted[target] = int(value) if target in numeric_fields else value
        return converted

    return convert


def passthrough(params: Json) -> Json:
    return dict(params)


def empty_params(_: Json) -> Json:
    return {}
