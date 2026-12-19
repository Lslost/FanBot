# plugin_manager —— 插件管理

在聊天里查看机器人已安装的插件及其加载状态、版本和使用说明。

## 指令

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/插件列表 [页码\|文本]` | `插件管理`、`plugin_list`、`plist` | 分页展示插件，传入 `文本` 可查看纯文本列表 |
| `/插件信息 [名称]` | `plugin_info` | 查看插件详情，省略名称时显示列表 |
| `/插件帮助` | `plugin_help` | 查看帮助 |

所有人均可使用。名称支持模糊匹配，匹配到多个时会列出候选。

## 实现方式

* **插件发现**：同时列出已加载的插件、`PLUGIN_MANAGER__PLUGIN_DIRS` 目录下尚未加载的本地插件，
  以及 pip 安装的 `nonebot-plugin-*` 第三方插件（`importlib.metadata` 扫描，带 60 秒缓存）。
  列表里的「已加载 / 未加载」只反映当前进程状态，插件是否加载由启动配置决定。
* **图片渲染**：Pillow 直接绘制（渐变头部、状态标签、来源标签、圆角卡片），
  不依赖 htmlrender / 浏览器 / 网络。适配器不支持图片时（例如 console 适配器）自动回退为文本。

## 配置

配置写在 `.env` 中，前缀为 `PLUGIN_MANAGER__`：

```dotenv
# 插件列表每页显示的插件数量（默认 9）
PLUGIN_MANAGER__PAGESIZE=9
# 需要扫描的本地插件目录
PLUGIN_MANAGER__PLUGIN_DIRS=["src/plugins"]
# 自定义中文字体（默认用系统的 Noto Sans CJK SC）
PLUGIN_MANAGER__FONT_PATH=
PLUGIN_MANAGER__FONT_BOLD_PATH=
# 是否显示 NoneBot 内置插件
PLUGIN_MANAGER__SHOW_BUILTIN=true
```

## 依赖

需要 `pillow`（图片渲染）与支持中文的字体。字体优先用 **Noto Sans CJK SC**，
找不到时依次退到思源黑体、文泉驿，都没有才会退回没有中文字形的 DejaVu
（这时日志会有警告，图上的中文会变成方块）；也可以用 `PLUGIN_MANAGER__FONT_PATH`
和 `PLUGIN_MANAGER__FONT_BOLD_PATH` 分别指定正文字体和标题字体。

装字体（注意别只装常规字重，粗体缺失时标题会掉进兜底字体）：

```bash
sudo apt install -y fonts-noto-cjk                # Debian / Ubuntu
sudo dnf install -y google-noto-sans-cjk-fonts    # Fedora
sudo pacman -S noto-fonts-cjk                     # Arch
```
