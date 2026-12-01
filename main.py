import nonebot

from src.adapters.onebot import Adapter

nonebot.init()
nonebot.get_driver().register_adapter(Adapter)
nonebot.load_from_json("plugin_index.json")

if __name__ == "__main__":
    nonebot.run()
