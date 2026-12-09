# -*- coding: utf-8 -*-
"""下载和风天气（QWeather）城市列表到 assets/weather/。

为什么需要单独下载
------------------
`China-City-List-latest.csv` 是和风天气的数据产品，其官方仓库
https://github.com/qwd/LocationList 未附带开源许可证，且和风天气开发者许可协议
（https://staticpages.qweather.com/legal/developers-eula.html）第 2.4.4 条
禁止向第三方再分发许可服务的全部或部分。因此本仓库**不包含**该文件，
由使用者自行从官方渠道获取。

用法
----
    python tools/fetch_city_list.py

下载后城市搜索功能即可使用（软件会提示缺失并降级为手动填写 Location ID）。
"""
import os
import sys
import urllib.request

URL = ("https://raw.githubusercontent.com/qwd/LocationList/HEAD/"
       "China-City-List-latest.csv")

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join(HERE, "assets", "weather", "China-City-List-latest.csv")


def main():
    if os.path.exists(DEST):
        print("已存在，无需重复下载：%s" % DEST)
        return 0

    os.makedirs(os.path.dirname(DEST), exist_ok=True)
    print("正在下载和风天气城市列表…")
    print("  来源：%s" % URL)
    req = urllib.request.Request(URL, headers={"User-Agent": "HW75Studio-fetch"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
    except Exception as e:  # noqa: BLE001
        print("下载失败：%s" % e, file=sys.stderr)
        print("请手动下载后放到：%s" % DEST, file=sys.stderr)
        return 1

    if not data.lstrip().startswith(b"Location_ID"):
        print("下载内容不是预期的 CSV（可能页面已变更），已放弃写入。",
              file=sys.stderr)
        return 1

    with open(DEST, "wb") as f:
        f.write(data)

    print("已保存：%s（%d 字节）" % (DEST, len(data)))
    print("城市搜索功能现在可用。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
