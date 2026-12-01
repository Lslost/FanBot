"""OneBot actions backed by Milky 1.3 APIs."""

import json
from pathlib import Path
import time
from typing import Any
from urllib.parse import unquote, urlsplit

from .action_types import ActionMapping, Json, MilkyCaller, empty_params, field_map
from .message_convert import milky_segment_to_onebot, normalize_message
from .msgId import UltimateSignedCompressor
from .state import protocol_state

# Milky requires metadata that OneBot's file_id-only API does not carry.
# Keep metadata from recently received private files, with a bounded cache.
PRIVATE_FILE_CACHE_SIZE = 4096


class MilkyAPIError(Exception):
    def __init__(self, response: Json):
        self.response = response
        super().__init__(response.get("message", "Milky API failed"))


async def call_data(caller: MilkyCaller, action: str, params: Json) -> Any:
    response = await caller(action, params)
    if response["status"] != "ok" or response["retcode"] != 0:
        raise MilkyAPIError(response)
    return response.get("data", {})


def remember_private_file(user_id: int, data: Json, is_self_send: bool | None) -> None:
    if not data.get("file_hash"):
        return
    info = {"user_id": user_id, "file_hash": data["file_hash"]}
    if is_self_send is not None:
        info["is_self_send"] = is_self_send
    private_files = protocol_state.get().private_files
    previous = private_files.pop(data["file_id"], {})
    private_files[data["file_id"]] = {**previous, **info}
    if len(private_files) > PRIVATE_FILE_CACHE_SIZE:
        private_files.popitem(last=False)


def remember_private_files(message: Json, self_id: int | None) -> None:
    if message["message_scene"] != "friend":
        return
    is_self_send = message["sender_id"] == self_id if self_id is not None else None
    for segment in message["segments"]:
        if segment["type"] == "file":
            remember_private_file(message["peer_id"], segment["data"], is_self_send)


def private_file_params(params: Json) -> Json:
    file_id = params["file_id"]
    data = {**protocol_state.get().private_files.get(file_id, {}), **params}
    if "user_id" not in data or "file_hash" not in data:
        raise ValueError(
            "Milky requires user_id and file_hash; provide them or first receive "
            "the private file during this gateway session"
        )
    return {
        "file_id": file_id,
        "user_id": int(data["user_id"]),
        "file_hash": data["file_hash"],
        "is_self_send": data.get("is_self_send", False),
    }


def file_uri(value: str) -> str:
    if "://" in value:
        return value
    return Path(value).absolute().as_uri()


def upload_params(params: Json) -> Json:
    value = params["file"]
    name = params.get("name")
    if not name and not value.startswith("base64://"):
        name = unquote(urlsplit(value.replace("\\", "/")).path.rsplit("/", 1)[-1])
    if not name:
        raise ValueError("name is required for this file source")
    data = {"file_uri": file_uri(value), "file_name": name}
    if "group_id" in params:
        data.update(
            group_id=int(params["group_id"]),
            parent_folder_id=params.get("folder_id") or params.get("folder") or "/",
        )
    else:
        data["user_id"] = int(params["user_id"])
    return data


def create_folder_params(params: Json) -> Json:
    if params.get("parent_id", "/") != "/":
        raise ValueError("Milky only supports creating folders in the group root")
    return {"group_id": int(params["group_id"]), "folder_name": params["name"]}


def leave_params(params: Json) -> Json:
    if params.get("is_dismiss") in (True, 1, "true", "1"):
        raise ValueError("Milky quit_group does not support dismissing a group")
    return {"group_id": int(params["group_id"])}


def notice_params(params: Json) -> Json:
    settings = {
        "pinned",
        "confirm_required",
        "is_show_edit_card",
        "tip_window",
        "send_new_member",
    }
    unsupported = settings.intersection(params)
    if unsupported:
        raise ValueError(
            "Milky does not expose announcement settings: "
            + ", ".join(sorted(unsupported))
        )
    result = {"group_id": int(params["group_id"]), "content": params["content"]}
    if params.get("image"):
        result["image_uri"] = file_uri(params["image"])
    return result


def group_files_data(data: Json) -> Json:
    return {
        "files": [
            {
                "group_id": item["group_id"],
                "file_id": item["file_id"],
                "file_name": item["file_name"],
                "file_size": item["file_size"],
                "upload_time": item["uploaded_time"],
                "dead_time": item.get("expire_time", 0),
                "download_times": item["downloaded_times"],
                "uploader": item["uploader_id"],
                "parent_folder_id": item["parent_folder_id"],
            }
            for item in data["files"]
        ],
        "folders": [
            {
                "group_id": item["group_id"],
                "folder_id": item["folder_id"],
                "folder_name": item["folder_name"],
                "create_time": item["created_time"],
                "modify_time": item["last_modified_time"],
                "creator": item["creator_id"],
                "total_file_count": item["file_count"],
                "parent_folder_id": item["parent_folder_id"],
            }
            for item in data["folders"]
        ],
    }


def announcements_data(data: Json) -> list[Json]:
    return [
        {
            "notice_id": item["announcement_id"],
            "sender_id": item["user_id"],
            "publish_time": item["time"],
            "message": {
                "text": item["content"],
                "images": [{"url": item["image_url"]}] if item.get("image_url") else [],
            },
        }
        for item in data["announcements"]
    ]


def forwarded_data(data: Json) -> Json:
    messages = []
    for item in data["messages"]:
        content = [
            milky_segment_to_onebot(segment, UltimateSignedCompressor.compress)
            for segment in item["segments"]
        ]
        messages.append(
            {
                "content": content,
                "sender": {
                    "nickname": item["sender_name"],
                    "avatar": item["avatar_url"],
                },
                "time": item["time"],
                "message_format": "array",
            }
        )
    return {"messages": messages}


def forward_id_params(params: Json) -> Json:
    forward_id = params.get("id") or params.get("message_id")
    if not forward_id:
        raise ValueError(
            "get_forward_msg requires id or message_id (forward resource ID)"
        )
    return {"forward_id": str(forward_id)}


async def credentials(params: Json, caller: MilkyCaller) -> Json:
    cookies = await call_data(caller, "get_cookies", {"domain": params["domain"]})
    token = await call_data(caller, "get_csrf_token", {})
    return {"cookies": cookies["cookies"], "csrf_token": int(token["csrf_token"])}


async def set_profile(params: Json, caller: MilkyCaller) -> Json:
    unsupported = params.keys() - {"nickname", "personal_note"}
    if unsupported:
        raise ValueError(
            "Milky cannot update profile fields: " + ", ".join(sorted(unsupported))
        )
    if "nickname" in params:
        await call_data(caller, "set_nickname", {"new_nickname": params["nickname"]})
    if "personal_note" in params:
        await call_data(caller, "set_bio", {"new_bio": params["personal_note"]})
    return {}


async def essence_messages(params: Json, caller: MilkyCaller) -> list[Json]:
    group_id = int(params["group_id"])
    result = []
    page = 0
    while True:
        data = await call_data(
            caller,
            "get_group_essence_messages",
            {
                "group_id": group_id,
                "page_index": page,
                "page_size": 50,
            },
        )
        for item in data["messages"]:
            result.append(
                {
                    "sender_id": item["sender_id"],
                    "sender_nick": item["sender_name"],
                    "sender_time": item["message_time"],
                    "operator_id": item["operator_id"],
                    "operator_nick": item["operator_name"],
                    "operator_time": item["operation_time"],
                    "message_id": UltimateSignedCompressor.compress(
                        "group", group_id, item["message_seq"]
                    ),
                }
            )
        if data["is_end"] or not data["messages"]:
            return result
        page += 1


def friend_categories(data: Json) -> list[Json]:
    categories: dict[int, Json] = {}
    for friend in data["friends"]:
        category = friend["category"]
        category_id = category["category_id"]
        item = categories.setdefault(
            category_id,
            {
                "categoryId": category_id,
                "categoryName": category["category_name"],
                "categoryMbCount": 0,
                "buddyList": [],
            },
        )
        item["buddyList"].append(
            {
                key: friend[key]
                for key in ("user_id", "nickname", "remark", "sex", "qid")
            }
        )
        item["categoryMbCount"] += 1
    return list(categories.values())


def doubt_requests(data: Json) -> list[Json]:
    return [
        {
            "flag": item["initiator_uid"],
            "uin": str(item["initiator_id"]),
            "msg": item["comment"],
            "source": item["via"],
            "time": str(item["time"]),
            "type": "doubt",
        }
        for item in data["requests"]
    ]


async def group_system_messages(params: Json, caller: MilkyCaller) -> Json:
    result: Json = {"invited_requests": [], "join_requests": []}
    for filtered in (False, True):
        data = await call_data(
            caller,
            "get_group_notifications",
            {
                "is_filtered": filtered,
                "limit": int(params.get("count", 50)),
            },
        )
        for item in data["notifications"]:
            if item["type"] not in {"join_request", "invited_join_request"}:
                continue
            invitation = item["type"] == "invited_join_request"
            flag = {
                "notification_seq": item["notification_seq"],
                "notification_type": item["type"],
                "group_id": item["group_id"],
                "is_filtered": filtered,
            }
            entry = {
                "request_id": item["notification_seq"],
                "group_id": item["group_id"],
                "checked": item["state"] != "pending",
                "actor": item.get("operator_id", 0),
                "flag": json.dumps(flag, separators=(",", ":")),
            }
            if invitation:
                entry["invitor_uin"] = item["initiator_id"]
                entry["requester_uin"] = item["target_user_id"]
                result["invited_requests"].append(entry)
            else:
                entry.update(
                    requester_uin=item["initiator_id"], message=item["comment"]
                )
                result["join_requests"].append(entry)
    return result


def avatar(params: Json) -> Json:
    if params.get("user_id") is not None:
        return {
            "url": f"https://thirdqq.qlogo.cn/g?b=qq&nk={int(params['user_id'])}&s=640"
        }
    group_id = int(params["group_id"])
    return {"url": f"https://p.qlogo.cn/gh/{group_id}/{group_id}/0"}


def muted_members(data: Json) -> list[Json]:
    now = time.time()
    return [
        {
            "uin": str(item["user_id"]),
            "nick": item["nickname"],
            "cardName": item["card"],
            "role": {"member": 2, "admin": 3, "owner": 4}[item["role"]],
            "shutUpTime": item["shut_up_end_time"],
            "memberRealLevel": item["level"],
            "memberSpecialTitle": item["title"],
            "joinTime": item["join_time"],
            "lastSpeakTime": item["last_sent_time"],
        }
        for item in data["members"]
        if item.get("shut_up_end_time", 0) > now
    ]


async def source_segments(message: Json, caller: MilkyCaller) -> list[Json]:
    """Convert incoming segments for forward APIs, resolving resource URLs."""
    result = []
    for segment in message["segments"]:
        kind, data = segment["type"], segment["data"]
        fields = {
            "text": ("text",),
            "mention": ("user_id",),
            "mention_all": (),
            "face": ("face_id", "is_large"),
            "reply": ("message_seq",),
            "light_app": ("json_payload",),
        }
        if kind in fields:
            result.append(
                {"type": kind, "data": {key: data[key] for key in fields[kind]}}
            )
        elif kind in {"image", "record", "video"}:
            url = data.get("temp_url")
            if not url:
                resource = await call_data(
                    caller,
                    "get_resource_temp_url",
                    {"resource_id": data["resource_id"]},
                )
                url = resource["url"]
            outgoing = {"uri": url}
            if kind == "image":
                outgoing.update(summary=data["summary"], sub_type=data["sub_type"])
            result.append({"type": kind, "data": outgoing})
        else:
            raise ValueError(f"Milky cannot resend incoming segment type: {kind}")
    return result


async def send_forward(params: Json, caller: MilkyCaller) -> Json:
    group = params.get("message_type") == "group" or (
        params.get("message_type") != "private" and "group_id" in params
    )
    peer_key = "group_id" if group else "user_id"
    peer_id = int(params[peer_key])
    nodes = params.get("messages") or params.get("message")
    if not nodes:
        raise ValueError("forward API requires messages or message")
    forwarded = []
    for node in nodes:
        data = node["data"] if node.get("type") == "node" else node
        if "id" in data:
            source = await call_data(
                caller,
                "get_message",
                UltimateSignedCompressor.decompress(int(data["id"])),
            )
            message = source["message"]
            sender = message.get("group_member") or message.get("friend") or {}
            forwarded.append(
                {
                    "user_id": message["sender_id"],
                    "sender_name": sender.get("nickname", ""),
                    "time": message["time"],
                    "segments": await source_segments(message, caller),
                }
            )
        else:
            content = data.get("content", data.get("message", data.get("segments", "")))
            forwarded_node = {
                "user_id": int(data.get("user_id", data.get("uin", 0))),
                "sender_name": data.get(
                    "name", data.get("nickname", data.get("sender_name", ""))
                ),
                "segments": normalize_message(
                    content,
                    lambda value: UltimateSignedCompressor.decompress(int(value)),
                ),
            }
            if "time" in data:
                forwarded_node["time"] = int(data["time"])
            forwarded.append(forwarded_node)
    details = {"messages": forwarded}
    for key in ("prompt", "summary", "title", "preview"):
        if params.get(key) is not None:
            details[key] = params[key]
    if "source" in params:
        details["title"] = params["source"]
    if "news" in params:
        details["preview"] = [item["text"] for item in params["news"]]
    sent = await call_data(
        caller,
        "send_group_message" if group else "send_private_message",
        {
            peer_key: peer_id,
            "message": [{"type": "forward", "data": details}],
        },
    )
    return {
        "message_id": UltimateSignedCompressor.compress(
            "group" if group else "friend", peer_id, sent["message_seq"]
        ),
        "message_seq": sent["message_seq"],
        "time": sent["time"],
    }


async def forward_single(params: Json, caller: MilkyCaller) -> Json:
    group = "group_id" in params
    peer_key = "group_id" if group else "user_id"
    peer_id = int(params[peer_key])
    source = await call_data(
        caller,
        "get_message",
        UltimateSignedCompressor.decompress(int(params["message_id"])),
    )
    segments = await source_segments(source["message"], caller)
    sent = await call_data(
        caller,
        "send_group_message" if group else "send_private_message",
        {
            peer_key: peer_id,
            "message": segments,
        },
    )
    return {
        "message_id": UltimateSignedCompressor.compress(
            "group" if group else "friend", peer_id, sent["message_seq"]
        )
    }


async def batch_delete_members(params: Json, caller: MilkyCaller) -> Json:
    group_id = int(params["group_id"])
    user_ids = [int(user_id) for user_id in params["user_ids"]]
    for user_id in user_ids:
        await call_data(
            caller,
            "kick_group_member",
            {
                "group_id": group_id,
                "user_id": user_id,
                "reject_add_request": False,
            },
        )
    return {}


async def quick_operation(params: Json, caller: MilkyCaller) -> Json:
    context, operation = params["context"], params["operation"]
    actions: list[tuple[str, Json]] = []
    if context["post_type"] == "message":
        group = context["message_type"] == "group"
        peer_key = "group_id" if group else "user_id"
        peer_id = int(context[peer_key])
        seq = context.get("message_seq")
        if seq is None:
            seq = UltimateSignedCompressor.decompress(int(context["message_id"]))[
                "message_seq"
            ]
        if operation.get("reply"):
            content = operation["reply"]
            segments = [{"type": "reply", "data": {"message_seq": int(seq)}}]
            if group and operation.get("at_sender"):
                segments.append(
                    {"type": "mention", "data": {"user_id": int(context["user_id"])}}
                )
            if operation.get("auto_escape") and isinstance(content, str):
                segments.append({"type": "text", "data": {"text": content}})
            else:
                segments.extend(
                    normalize_message(
                        content,
                        lambda value: UltimateSignedCompressor.decompress(int(value)),
                    )
                )
            actions.append(
                (
                    "send_group_message" if group else "send_private_message",
                    {peer_key: peer_id, "message": segments},
                )
            )
        if group:
            if operation.get("delete"):
                actions.append(
                    (
                        "recall_group_message",
                        {"group_id": peer_id, "message_seq": int(seq)},
                    )
                )
            if operation.get("kick"):
                actions.append(
                    (
                        "kick_group_member",
                        {
                            "group_id": peer_id,
                            "user_id": int(context["user_id"]),
                            "reject_add_request": False,
                        },
                    )
                )
            if operation.get("ban"):
                actions.append(
                    (
                        "set_group_member_mute",
                        {
                            "group_id": peer_id,
                            "user_id": int(context["user_id"]),
                            "duration": int(operation.get("ban_duration", 1800)),
                        },
                    )
                )
    elif context["post_type"] == "request" and "approve" in operation:
        approve = operation["approve"]
        if context["request_type"] == "friend":
            if "remark" in operation:
                raise ValueError("Milky does not support setting friend remarks")
            request = {
                "initiator_uid": context["flag"],
                "is_filtered": context.get("is_filtered", False),
            }
            if not approve:
                request["reason"] = operation.get("reason", "")
            actions.append(
                (
                    "accept_friend_request" if approve else "reject_friend_request",
                    request,
                )
            )
        else:
            flag = json.loads(context["flag"])
            if flag.get("request_kind") == "invitation":
                actions.append(
                    (
                        "accept_group_invitation"
                        if approve
                        else "reject_group_invitation",
                        {
                            "group_id": flag["group_id"],
                            "invitation_seq": flag["invitation_seq"],
                        },
                    )
                )
            else:
                request = {
                    "group_id": flag["group_id"],
                    "notification_seq": flag["notification_seq"],
                    "notification_type": flag["notification_type"],
                    "is_filtered": flag.get("is_filtered", False),
                }
                if not approve:
                    request["reason"] = operation.get("reason", "")
                actions.append(
                    (
                        "accept_group_request" if approve else "reject_group_request",
                        request,
                    )
                )
    for action, payload in actions:
        await call_data(caller, action, payload)
    return {}


EXTENDED_ACTIONS = {
    "batch_delete_group_member": ActionMapping(
        "", empty_params, handler=batch_delete_members
    ),
    ".handle_quick_operation": ActionMapping("", empty_params, handler=quick_operation),
    "forward_group_single_msg": ActionMapping("", empty_params, handler=forward_single),
    "forward_friend_single_msg": ActionMapping(
        "", empty_params, handler=forward_single
    ),
    "can_send_image": ActionMapping(
        "", empty_params, local_response=lambda _: {"yes": True}
    ),
    "can_send_record": ActionMapping(
        "", empty_params, local_response=lambda _: {"yes": True}
    ),
    "get_csrf_token": ActionMapping(
        "get_csrf_token", empty_params, lambda data: {"token": int(data["csrf_token"])}
    ),
    "get_credentials": ActionMapping("", empty_params, handler=credentials),
    "set_group_leave": ActionMapping("quit_group", leave_params),
    "set_qq_avatar": ActionMapping(
        "set_avatar", lambda p: {"uri": file_uri(p["file"])}
    ),
    "get_qq_avatar": ActionMapping("", empty_params, local_response=avatar),
    "set_group_portrait": ActionMapping(
        "set_group_avatar",
        lambda p: {"group_id": int(p["group_id"]), "image_uri": file_uri(p["file"])},
    ),
    "set_qq_profile": ActionMapping("", empty_params, handler=set_profile),
    "upload_group_file": ActionMapping("upload_group_file", upload_params),
    "upload_private_file": ActionMapping("upload_private_file", upload_params),
    "get_group_root_files": ActionMapping(
        "get_group_files",
        field_map({"group_id": "group_id"}, {"parent_folder_id": "/"}),
        group_files_data,
    ),
    "get_group_files_by_folder": ActionMapping(
        "get_group_files",
        field_map({"group_id": "group_id", "folder_id": "parent_folder_id"}),
        group_files_data,
    ),
    "get_private_file_url": ActionMapping(
        "get_private_file_download_url",
        private_file_params,
        lambda data: {"url": data["download_url"]},
    ),
    "create_group_file_folder": ActionMapping(
        "create_group_folder", create_folder_params
    ),
    "delete_group_folder": ActionMapping(
        "delete_group_folder",
        field_map({"group_id": "group_id", "folder_id": "folder_id"}),
    ),
    "delete_group_file": ActionMapping(
        "delete_group_file", field_map({"group_id": "group_id", "file_id": "file_id"})
    ),
    "move_group_file": ActionMapping(
        "move_group_file",
        field_map(
            {
                "group_id": "group_id",
                "file_id": "file_id",
                "parent_directory": "parent_folder_id",
                "target_directory": "target_folder_id",
            }
        ),
    ),
    "rename_group_file": ActionMapping(
        "rename_group_file",
        field_map(
            {
                "group_id": "group_id",
                "file_id": "file_id",
                "current_parent_directory": "parent_folder_id",
                "new_name": "new_file_name",
            }
        ),
    ),
    "rename_group_file_folder": ActionMapping(
        "rename_group_folder",
        field_map(
            {
                "group_id": "group_id",
                "folder_id": "folder_id",
                "new_folder_name": "new_folder_name",
            }
        ),
    ),
    "_send_group_notice": ActionMapping("send_group_announcement", notice_params),
    "_get_group_notice": ActionMapping(
        "get_group_announcements",
        field_map({"group_id": "group_id"}),
        announcements_data,
    ),
    "_delete_group_notice": ActionMapping(
        "delete_group_announcement",
        field_map({"group_id": "group_id", "notice_id": "announcement_id"}),
    ),
    "get_forward_msg": ActionMapping(
        "get_forwarded_messages", forward_id_params, forwarded_data
    ),
    "send_forward_msg": ActionMapping("", empty_params, handler=send_forward),
    "send_group_forward_msg": ActionMapping(
        "",
        empty_params,
        handler=lambda p, call: send_forward({**p, "message_type": "group"}, call),
    ),
    "send_private_forward_msg": ActionMapping(
        "",
        empty_params,
        handler=lambda p, call: send_forward({**p, "message_type": "private"}, call),
    ),
    "get_essence_msg_list": ActionMapping("", empty_params, handler=essence_messages),
    "get_friends_with_category": ActionMapping(
        "get_friend_list", field_map({"no_cache": "no_cache"}), friend_categories
    ),
    "get_doubt_friends_add_request": ActionMapping(
        "get_friend_requests",
        field_map({"count": "limit"}, {"limit": 50, "is_filtered": True}),
        doubt_requests,
    ),
    "set_doubt_friends_add_request": ActionMapping(
        "accept_friend_request",
        field_map({"flag": "initiator_uid"}, {"is_filtered": True}),
    ),
    "get_group_system_msg": ActionMapping(
        "", empty_params, handler=group_system_messages
    ),
    "get_group_shut_list": ActionMapping(
        "get_group_member_list",
        field_map({"group_id": "group_id"}, {"no_cache": True}),
        muted_members,
    ),
}
