"""离线验证 OneBot 消息、国服 SDK 边界和水鱼请求。"""

import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import nonebot

from src.adapters.onebot import Adapter, Bot

nonebot.init(_env_file=None, driver="~fastapi", command_start={"/", ""}, log_level="ERROR")
nonebot.get_driver().register_adapter(Adapter)
plugin = nonebot.load_plugin("src.plugins.maimai_sync")
assert plugin is not None
mai = plugin.module
from src.plugins.maimai_sync import sync_scores  # noqa: E402
from src.plugins.maimai_sync.sync import (  # noqa: E402
    SyncError,
    Score,
    arcade,
    changes as get_changes,
    make_catalog,
)

QR = "SGWCMAID" + "0" * 76
TOKEN = "ab" * 64
SONGS = [
    {"id": "1", "title": "曲", "type": "SD", "level": ["1"] * 4},
    {"id": "10001", "title": "曲", "type": "DX", "level": ["1"] * 5},
]
SCORE = {"musicId": 10001, "level": 3, "achievement": 1001234, "dx_score": 1234}
OLD = {
    "song_id": 10001,
    "level_index": 3,
    "achievements": 99.5,
    "dxScore": 1260,
    "fc": "app",
    "fs": "fsdp",
}


def changes(scores, records, catalog):
    return get_changes([Score.from_arcade(row) for row in scores], records, catalog)


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_validate_import_token(self):
        client = httpx.AsyncClient
        for status, payload in (
            (200, {"message": "ok", "username": "fixture"}),
            (200, {"message": "error"}),
            (400, {"message": "导入token有误"}),
        ):

            def respond(request):
                self.assertEqual(
                    str(request.url),
                    "https://www.diving-fish.com/api/maimaidxprober/player/validate",
                )
                self.assertEqual(request.headers["Import-Token"], TOKEN)
                return httpx.Response(status, json=payload)

            with patch.object(
                httpx,
                "AsyncClient",
                side_effect=lambda **kwargs: client(
                    transport=httpx.MockTransport(respond), **kwargs
                ),
            ):
                if payload["message"] == "ok":
                    await mai.validate_token(TOKEN)
                else:
                    with self.assertRaises(SyncError):
                        await mai.validate_token(TOKEN)

    def test_merge_and_skip(self):
        catalog = make_catalog(SONGS + [dict(SONGS[0], id="2")])
        updates, skipped = changes(
            [
                SCORE,
                dict(SCORE, dx_score=1280, achievement=980000),
                dict(SCORE, musicId=1),
                dict(SCORE, musicId=9999),
                dict(SCORE, level=9),
            ],
            [OLD],
            catalog,
        )
        self.assertEqual(skipped, 3)
        self.assertEqual(
            updates,
            [
                {
                    "title": "曲",
                    "type": "DX",
                    "level_index": 3,
                    "achievements": 100.1234,
                    "dxScore": 1280,
                    "fc": "app",
                    "fs": "fsdp",
                }
            ],
        )

    def test_new_sd_and_dx(self):
        updates, skipped = changes([dict(SCORE, musicId=1), SCORE], [], make_catalog(SONGS))
        self.assertEqual(skipped, 0)
        self.assertEqual([r["type"] for r in updates], ["SD", "DX"])
        self.assertTrue(all(r["fc"] == r["fs"] == "" for r in updates))

    async def run_sync(self, history, post=None):
        def respond(request):
            self.assertEqual(request.url.host, "www.diving-fish.com")
            self.assertNotIn(TOKEN, str(request.url))
            self.assertNotIn(QR.encode(), request.content)
            if request.url.path.endswith("/music_data"):
                self.assertNotIn("Import-Token", request.headers)
                return httpx.Response(200, json=SONGS)
            self.assertEqual(request.headers["Import-Token"], TOKEN)
            if request.method == "GET":
                self.assertEqual(request.url.path, "/api/maimaidxprober/player/records")
                return history
            self.assertEqual(request.url.path, "/api/maimaidxprober/player/update_records")
            self.assertEqual(request.method, "POST")
            self.assertIsNotNone(post, "不应写入水鱼")
            self.payload = json.loads(request.content)
            return post

        client = httpx.AsyncClient
        with (
            patch.object(
                arcade, "get_uid_encrypted", new_callable=AsyncMock, return_value=b"user"
            ) as identify,
            patch.object(
                arcade, "get_user_scores", new_callable=AsyncMock, return_value=[SCORE]
            ) as fetch,
            patch("src.plugins.maimai_sync.sync._expires", 0),
            patch.object(
                httpx,
                "AsyncClient",
                side_effect=lambda **kwargs: client(
                    transport=httpx.MockTransport(respond), **kwargs
                ),
            ),
        ):
            result = await sync_scores(QR, TOKEN)
            identify.assert_awaited_once_with(QR)
            fetch.assert_awaited_once_with(b"user")
            return result

    async def test_post(self):
        result = await self.run_sync(
            httpx.Response(200, json={"records": [OLD]}),
            httpx.Response(200, json={"message": "更新成功", "creates": 0, "updates": 1}),
        )
        self.assertIn("更新 1", result)
        self.assertEqual(self.payload[0]["dxScore"], 1260)
        self.assertEqual(self.payload[0]["fs"], "fsdp")
        self.assertEqual(self.payload[0]["achievements"], 100.1234)

    async def test_no_changes(self):
        result = await self.run_sync(
            httpx.Response(200, json={"records": [dict(OLD, achievements=101)]})
        )
        self.assertIn("无需更新", result)

    async def test_invalid_token_and_bad_responses(self):
        for response in (
            httpx.Response(400, json={"message": "导入token有误"}),
            httpx.Response(403),
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, json={"message": "error"}),
        ):
            with self.assertRaises(SyncError):
                await self.run_sync(response)
        with self.assertRaises(SyncError):
            await self.run_sync(
                httpx.Response(200, json={"records": []}),
                httpx.Response(200, json={"message": "失败"}),
            )

    async def test_bad_qr(self):
        with (
            patch.object(
                arcade, "get_uid_encrypted", new_callable=AsyncMock, side_effect=RuntimeError(QR)
            ),
            patch.object(httpx, "AsyncClient") as client,
        ):
            with self.assertRaises(SyncError) as error:
                await sync_scores(QR, TOKEN)
            self.assertNotIn(QR, str(error.exception))
            client.assert_not_called()


class CommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.store = mai.TokenStore(self.directory)
        store_patch = patch.object(mai, "_tokens", self.store)
        store_patch.start()
        self.addCleanup(store_patch.stop)
        self.addCleanup(mai.cancel_prompt, 11)

    async def dispatch(self, text, group=False, qq=11, bot_id=10):
        event = Adapter.json_to_event(
            {
                "post_type": "message",
                "time": 0,
                "self_id": bot_id,
                "message_id": 23,
                "message_type": "group" if group else "private",
                "user_id": qq,
                "sub_type": "normal" if group else "friend",
                "sender": {},
                "font": 0,
                "message": [{"type": "text", "data": {"text": text}}],
                "raw_message": text,
                **({"group_id": 99} if group else {}),
            }
        )
        bot = Bot(nonebot.get_adapter(Adapter), str(bot_id))
        with patch.object(Bot, "send", new_callable=AsyncMock) as send:
            await bot.handle_event(event)
        sent = [str(call.kwargs["message"]) for call in send.await_args_list]
        for secret in (QR, TOKEN):
            self.assertNotIn(secret, str(sent) + event.get_log_string() + event.model_dump_json())
        return sent

    async def test_bind_and_prompt(self):
        with (
            patch.object(mai, "validate_token") as validate,
            patch.object(mai, "sync_scores", return_value="完成") as run,
        ):
            self.assertIn("绑定导入令牌", (await self.dispatch("同步水鱼"))[0])
            self.assertIn("绑定导入令牌", (await self.dispatch(f"同步水鱼 {QR}"))[0])
            self.assertIn("已将", (await self.dispatch(f"/绑定导入令牌 {TOKEN}"))[0])
            validate.assert_awaited_once_with(TOKEN)
            # 模拟进程重启，并确认数据库中没有明文凭据。
            self.assertEqual(mai.TokenStore(self.directory).get(11), TOKEN)
            self.assertNotIn(TOKEN.encode(), self.store.database.read_bytes())
            self.assertEqual(self.store.key.stat().st_mode & 0o077, 0)
            self.assertIn("二维码字符串", (await self.dispatch("maiu"))[0])
            await self.dispatch("早安")
            await self.dispatch(QR, group=True)
            await self.dispatch(QR, qq=12)
            await self.dispatch(QR, bot_id=9)
            run.assert_not_awaited()
            self.assertEqual((await self.dispatch(QR))[-1], "完成")
            await self.dispatch(QR)
            run.assert_awaited_once_with(QR, TOKEN)

    async def test_override_and_unbind(self):
        self.store.save(11, TOKEN)
        other = "ef" * 64
        with patch.object(mai, "sync_scores", return_value="完成") as run:
            await self.dispatch(f"同步水鱼 {QR} {other}")
            run.assert_awaited_with(QR, other)
            await self.dispatch(f"同步水鱼 {QR}")
            run.assert_awaited_with(QR, TOKEN)
            self.assertIn("绑定导入令牌", (await self.dispatch("同步水鱼", qq=12))[0])
            await self.dispatch("同步水鱼")
            await self.dispatch("解绑导入令牌")
            await self.dispatch(QR)
            self.assertEqual(run.await_count, 2)
            self.assertIsNone(self.store.get(11))

    async def test_invalid_rebind_and_oauth(self):
        self.store.save(11, TOKEN)
        with patch.object(mai, "validate_token", side_effect=SyncError("无效")) as validate:
            self.assertEqual(await self.dispatch("绑定水鱼"), [])
            self.assertEqual(await self.dispatch("绑定水鱼 BCDF-GHJK-MNPQ"), [])
            await self.dispatch(f"绑定导入令牌 {TOKEN}", group=True)
            validate.assert_not_awaited()
            self.assertIn("无效", (await self.dispatch("绑定导入令牌 " + "b" * 128))[0])
            self.assertEqual(self.store.get(11), TOKEN)

    async def test_prompt_expires(self):
        self.store.save(11, TOKEN)
        await self.dispatch("同步水鱼")
        mai.cancel_prompt(11)
        with patch.object(mai, "sync_scores") as run:
            self.assertIn("先私聊", (await self.dispatch(QR))[0])
            run.assert_not_awaited()

    async def test_private(self):
        with patch.object(mai, "sync_scores", return_value="完成") as run:
            sent = await self.dispatch(f"/同步水鱼 {QR}\n{TOKEN}")
            run.assert_awaited_once_with(QR, TOKEN)
            self.assertEqual(sent[-1], "完成")

    async def test_friend_command(self):
        scores = [Score(("曲", "DX"), 3, 98.0, 1250)]
        with (
            patch.object(mai._friends, "scores", return_value=scores) as read,
            patch.object(mai, "upload", return_value="已同步") as upload,
            patch.object(mai, "sync_scores") as qr,
        ):
            sent = await self.dispatch(f"同步水鱼 好友 {TOKEN}")
            self.assertEqual(sent[-1], "已同步")
            read.assert_awaited_once_with(11, "好友")
            upload.assert_awaited_once_with(scores, TOKEN)
            self.store.save(11, TOKEN)
            await self.dispatch("同步水鱼 好友")
            self.assertEqual(upload.await_count, 2)
            upload.assert_awaited_with(scores, TOKEN)
            qr.assert_not_awaited()

    async def test_reject_group_binding(self):
        with patch.object(mai._friends, "bind") as bind:
            await self.dispatch("绑定舞萌 123456789012345", True)
            await self.dispatch("解绑舞萌 123456789012345")
            bind.assert_not_awaited()

    async def test_group_and_invalid_input(self):
        with patch.object(mai, "sync_scores") as run:
            self.assertIn("请私聊", (await self.dispatch(f"maiu {QR} {TOKEN}", True))[0])
            self.assertIn("84 位", (await self.dispatch(f"舞萌同步 bad {TOKEN}"))[0])
            self.assertIn("Token", (await self.dispatch(f"同步水鱼 {QR} bad"))[0])
            self.assertEqual(await self.dispatch("早安"), [])
            run.assert_not_awaited()

    async def test_duplicate_and_cleanup(self):
        async def concurrent(*args):
            duplicate = await self.dispatch(f"同步水鱼 {QR} {TOKEN}")
            self.assertIn("进行中", duplicate[0])
            raise asyncio.TimeoutError

        with patch.object(mai, "sync_scores", side_effect=concurrent) as run:
            sent = await self.dispatch(f"同步水鱼 {QR} {TOKEN}")
            self.assertIn("超时", sent[-1])
            self.assertEqual(run.await_count, 1)
            self.assertFalse(mai._active_users)
            self.assertFalse(mai._active_tokens)


class FriendTests(unittest.IsolatedAsyncioTestCase):
    code = "123456789012345"

    def setUp(self):
        from src.plugins.maimai_sync.net import NetClient
        from src.plugins.maimai_sync.friends import Friends, Config

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.friends = Friends(
            Config(maimai_sync_friend_code="223456789012345", maimai_sync_net_cookie="_t=test"),
            Path(directory.name) / "friends.db",
        )
        self.net = AsyncMock(spec=NetClient)
        self.friends.net = self.net

    async def test_bind_and_unbind(self):
        self.net.status.side_effect = ["none", "none", "received"]
        await self.friends.bind(1, "绑定舞萌", [self.code])
        with self.assertRaises(SyncError):
            await self.friends.bind(2, "绑定舞萌", [self.code])
        with self.assertRaises(SyncError):
            await self.friends.bind(1, "确认舞萌绑定", [])
        self.net.accept.assert_not_awaited()
        await self.friends.bind(1, "确认舞萌绑定", [])
        self.net.accept.assert_awaited_once_with(self.code)
        await self.friends.scores(1, "好友")
        self.net.scores.assert_awaited_once_with(self.code)
        with self.assertRaises(SyncError):
            await self.friends.scores(2, self.code)
        with self.assertRaises(SyncError):
            await self.friends.scores(1, "999999999999999")
        await self.friends.bind(1, "解绑舞萌", [])
        with self.assertRaises(SyncError):
            await self.friends.scores(1, "好友")

    async def test_reject_existing_and_expired(self):
        for state in ("friend", "received", "sent"):
            self.net.status.return_value = state
            with self.assertRaises(SyncError):
                await self.friends.bind(1, "绑定舞萌", [self.code])
        self.friends.pending[1] = self.code, 0
        with self.assertRaises(SyncError):
            await self.friends.bind(1, "确认舞萌绑定", [])
        self.net.accept.assert_not_awaited()

    def test_parse_relation(self):
        from src.plugins.maimai_sync.net import relation

        self.assertEqual(
            relation(
                f'<form><input name="idx" value="{self.code}"><button name="invite"/></form>',
                self.code,
            ),
            "none",
        )
        self.assertEqual(
            relation('<div>收到的好友申请<img src="/icon_each.png"></div>', self.code), "received"
        )
        self.assertEqual(relation('<div>好友<img src="/icon_each.png"></div>', self.code), "friend")
        with self.assertRaises(SyncError):
            relation("<html>登录过期</html>", self.code)

    def page(self, diff, mode, value):
        return f"""<html><input name="idx" value="{self.code}">
        <select name="scoreType"><option value="{mode}" selected></option></select>
        <div class="music_{diff}_score_back">
          <img class="music_kind_icon" src="/img/music_dx.png">
          <div class="music_name_block">曲</div>
          <table><tr><td class="{diff}_score_label">10</td>
          <td class="{diff}_score_label">{value}</td></tr>
          <tr><td class="t_l"><img src="/music_icon_app.png"></td>
          <td class="t_r f_0"><img src="/music_icon_fdxp.png?v=1">
          <img src="/music_icon_fc.png"></td></tr></table>
        </div></html>"""

    def test_parse_opponent(self):
        from src.plugins.maimai_sync.net import parse_page

        page = self.page("master", 2, "100.2345%")
        self.assertEqual(
            parse_page(page, self.code, 3, 2), {("曲", "DX"): (100.2345, "fc", "fsdp")}
        )
        self.assertFalse(parse_page(self.page("master", 2, "― %"), self.code, 3, 2))
        for invalid in (
            page[:-7],
            page.replace(self.code, "9999"),
            page.replace("100.2345%", "bad"),
        ):
            with self.assertRaises(SyncError):
                parse_page(invalid, self.code, 3, 2)

    async def test_combined_pages(self):
        from src.plugins.maimai_sync.net import DIFFICULTIES, NetClient

        self.net.status.return_value = "friend"
        self.net.page.side_effect = [
            self.page(diff, mode, "1,299" if mode == 1 else "100.2345%")
            for diff in DIFFICULTIES
            for mode in (2, 1)
        ]
        scores = await NetClient.scores(self.net, self.code)
        self.assertEqual(len(scores), 5)
        updates, skipped = get_changes(scores, [OLD], make_catalog(SONGS))
        self.assertEqual(skipped, 0)
        self.assertEqual(updates[3]["fc"], "app")
        self.assertEqual(updates[0]["fc"], "fc")
        self.assertEqual(updates[3]["dxScore"], 1299)
        self.assertEqual(updates[0]["fs"], "fsdp")

    async def test_net_session(self):
        from src.plugins.maimai_sync.net import BASE, NetClient

        net = NetClient("_t=fixture; session=example")
        self.addAsyncCleanup(net.session.close)
        response = MagicMock()
        response.__aenter__.return_value.status = 302
        with (
            patch.object(net.session, "get", return_value=response),
            patch.object(net.session, "post", return_value=response) as post,
        ):
            with self.assertRaisesRegex(SyncError, "会话无效"):
                await net.status(self.code)
            with patch.object(net, "status", return_value="friend") as verify:
                await net.accept(self.code)
                verify.assert_awaited_once_with(self.code)
            post.assert_called_once_with(
                BASE / "accept/allow/",
                data={"idx": self.code, "allow": "", "token": "fixture"},
                allow_redirects=False,
            )
