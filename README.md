# epg

多源合并的 XMLTV 节目单，用 GitHub Actions 定时抓取 + GitHub Pages 静态托管，给 TVBox / DIYP / TiviMate / Kodi 当 EPG 用。

不跑任何后端：脚本在 Actions 里跑，产物作为 Pages 构件发布，仓库里只有代码，不会有几百 MB 的历史堆积。

## 订阅地址

部署完成后（仓库名 `epg`，账号 `qdpdwjx`）：

| 用途 | 地址 |
| --- | --- |
| 完整包（约 500 个频道） | `https://qdpdwjx.github.io/epg/epg.xml.gz` |
| 未压缩版（体积大，给不认 gz 的播放器） | `https://qdpdwjx.github.io/epg/epg.xml` |
| 精简包（央视 + 卫视 + 港澳台，弱设备用） | `https://qdpdwjx.github.io/epg/epg-mini.xml.gz` |
| 按清单出包（只含 `playlist/wjx.txt` 里的频道） | `https://qdpdwjx.github.io/epg/epg-wjx.xml.gz` |
| 清单频道对照表 | `https://qdpdwjx.github.io/epg/epg-wjx-channels.txt` |
| 频道对照表 | `https://qdpdwjx.github.io/epg/channels.txt` |
| 直播清单 m3u（wjx，头部带三源 EPG） | `https://qdpdwjx.github.io/epg/wjx.m3u` |
| 按清单出包（mao 那套山东移动源） | `https://qdpdwjx.github.io/epg/epg-mao.xml.gz` |
| 直播清单 m3u（mao，头部带三源 EPG） | `https://qdpdwjx.github.io/epg/mao.m3u` |
| 生成状态 / 各源成败 | `https://qdpdwjx.github.io/epg/status.json` |

## 国内加速（jsDelivr）

`*.github.io` 在国内经常抽风，所以工作流会把产物额外推到一个 `dist` 分支（每次单条提交强推，仓库不会堆积历史），由 jsDelivr 回源。

**取用顺序：Pages → `fastly.jsdelivr.net` → `gcore.jsdelivr.net`。** Pages 是构建完立刻发布，最新；fastly 清缓存响应最快；gcore 的边缘缓存刷新最慢，实测会落后一到两轮构建（`status.json`、清单包可能还是上一版的），所以只当备用。`testingcf.jsdelivr.net` 表现和 fastly 接近，也可以顶替。

| 用途 | 加速地址（推荐 fastly） |
| --- | --- |
| 完整包 | `https://fastly.jsdelivr.net/gh/qdpdwjx/epg@dist/epg.xml.gz` |
| 未压缩版 | `https://fastly.jsdelivr.net/gh/qdpdwjx/epg@dist/epg.xml` |
| 精简包 | `https://fastly.jsdelivr.net/gh/qdpdwjx/epg@dist/epg-mini.xml.gz` |
| 清单专用包 | `https://fastly.jsdelivr.net/gh/qdpdwjx/epg@dist/epg-wjx.xml.gz` |
| 生成状态 | `https://fastly.jsdelivr.net/gh/qdpdwjx/epg@dist/status.json` |

备用（gcore）同路径，只换主机：`https://gcore.jsdelivr.net/gh/qdpdwjx/epg@dist/<同名文件>`。

注意事项：

- 别用 `cdn.jsdelivr.net`，在很多国内网络下会被重置
- 判断"是仓库没更新还是 CDN 缓存旧"：拿 `https://gcore.jsdelivr.net/gh/qdpdwjx/epg@<commit-sha>/status.json` 对照，固定 commit 的地址一定是最新的
- jsDelivr 单文件上限 20 MB，`epg.xml` 目前 13 MB 左右还在限内，以后真涨到 20 MB 以上这条就只能用 `.gz` 或走 Pages
- 分支文件会被 CDN 缓存，工作流推完会自动调 `purge.jsdelivr.net` 清一次；手动清可以把 URL 换成 `https://purge.jsdelivr.net/gh/qdpdwjx/epg@dist/epg-wjx.xml.gz`，purge 之后 gcore 也可能要几分钟到几十分钟才回源
- 想拿固定不变的地址（缓存更久），可以给 `dist` 打个日期 tag，用 `@tag` 引用，但每次都得换地址

## 在 TVBox 里怎么填

```json
{
  "epg": "https://qdpdwjx.github.io/epg/epg.xml.gz"
}
```

要按频道指定不同 EPG 时用 `url|频道名` 的形式：

```json
{
  "epg": "https://qdpdwjx.github.io/epg/epg.xml.gz|CCTV1,湖南卫视"
}
```

m3u 头部：

```
#EXTM3U x-tvg-url="https://qdpdwjx.github.io/epg/epg.xml.gz"
```

DIYP 的 EPG 接口直接填上面任意一个 `.xml.gz` 地址。

播放器支持填多个 EPG 源时，按 `Pages → fastly → gcore` 的顺序排，前面的取不到再落到下一个。

## 频道 id 规则

统一成「中文频道名」的大写无空格形式，这是国内 m3u 最常用的 `tvg-id` 写法：

- `CCTV1`、`CCTV5+`、`CCTV4K`
- `湖南卫视`、`东方卫视`、`凤凰中文`
- CCTV 数字频道额外生成 `CCTV-1` 这种带连字符的别名，两种写法都能匹配
- 名字里的「高清 / 超清 / HD」后缀会被去掉，`湖南卫视高清` → `湖南卫视`

对不上的频道，查 `channels.txt` 后把自己的 m3u 里 `tvg-id` 改成表里的 id，或者在 `aliases.json` 里加一条映射。

## 按清单出包（只给某一套直播源配 EPG）

`playlist/wjx.txt` 是山东移动 IPTV 的 TXT 直播源清单。脚本会把这些频道名当输出 id，从合并结果里取出对应节目，生成 `epg-wjx.xml.gz`，播放器按频道名就能直接对上，不用改 m3u。

在 `sources.json` 的 `channel_lists` 里加一条即可支持多套源：

```json
"channel_lists": [
  { "name": "wjx", "file": "playlist/wjx.txt", "output": "epg-wjx" },
  { "name": "mao", "file": "playlist/mao.txt", "output": "epg-mao" }
]
```

`playlist/wjx.m3u` 是同一套源的 m3u 版，构建时会原样拷进产物目录（脚本只拷 `.m3u`/`.m3u8`，TXT 源不拷），所以能直接订阅 `https://qdpdwjx.github.io/epg/wjx.m3u`。它的头部写了三路 EPG，按 Pages → fastly → gcore 排：

```
#EXTM3U x-tvg-url="Pages地址&fastly地址&gcore地址"
```

`&` 分隔是 TVBox 认的写法，遇到前面的取不到会落到下一个；如果你的播放器不认多源，把 `x-tvg-url` 换成想要的那一路即可。

清单里对不上的频道不会硬塞数据，`status.json` 的 `channel_lists[].missing_names` 会列出来；`epg-wjx-channels.txt` 则给出「清单原名 → 内部 id → 节目数」，方便判断是缺数据还是名字没映射（映射加在 `aliases.json`）。

已知现有源覆盖不到的方向：青岛黄岛综合/即墨，泰安的新泰/东平/肥城，潍坊高新区，以及短剧影视、民视新闻以外的部分境外付费频道（电影娱乐信息/1905 等）。这类区县台基本只有本地广电内网才有节目单，公开源大面积缺。

## 数据源

`sources.json` 里按 `priority` 排序，数字小的优先：同一个频道同一时段，优先源的节目会保留，后面的源只补空档。

默认启用八个：

| 源 | 说明 |
| --- | --- |
| SD-EPG（sdm.xml.gz） | 山东移动本地源，青岛 QTV / 地市台，首源 |
| SD-EPG-agg（sggc.xml.gz） | 同仓库聚合包，地市台能更新到明天，补 sdm 里已过期的频道 |
| sumingyd（epg.xml.gz） | 山东电信直播源整理者自建，1301 频道，含崂山/黄岛生活/莱西/平度/龙口/泰山等区县台，带 desc。解压 90MB，`only_lists` 限定只补清单频道，不进完整包 |
| SD-EPG-false（false.xml.gz） | 同仓库潍坊区县小包，补高密综合/诸城/寿光等 |
| 112114 原站 | 地市台数据最新，海外访问偶尔超时，失败自动跳过 |
| 112114（Gitee 镜像） | 国内直连稳，节目表可能晚一天 |
| epg.pw 中国区 | 频道最多（700+），原始时区 `+0000`，脚本统一转 `+0800` |
| 51zmt（Gitee 镜像） | 央视/卫视时间准，补 112114 缺的时段 |

增删源只改 `sources.json`，`enabled` 置 `false` 即可停用；优先级靠 `priority` 调。加新源只要能返回 XMLTV 就行，不限定域名。

脚本还留了一条非 XMLTV 接口的解析分支（`"type": "iqilu"`，对应山东广电闪电新闻的 `program/qilu`，只给齐鲁频道当天档期），默认没启用，需要时把下面这段加回 `sources` 即可：

 `"type": "iqilu"` + `"channel": "山东齐鲁"` 声明，脚本会把它解析成 XMLTV 再参与合并：

```json
{
  "name": "iqilu-qilu",
  "type": "iqilu",
  "channel": "山东齐鲁",
  "url": "https://sdxw.iqilu.com/v1/app/play/program/qilu",
  "priority": 0
}
```

源里频道多但只想要其中一小撮时，加 `"only_lists": true`：该源只往 `channel_lists` 里的频道补数据，不参与完整包，避免几百 MB 的大包把 `epg.xml` 撑大。

## 参数

`sources.json` 顶部：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `days_ahead` | 3 | 往后保留几天节目 |
| `hours_back` | 12 | 往前保留几小时（支持回看） |
| `timeout` | 40 | 单源请求超时（秒） |
| `retries` | 1 | 失败重试次数 |
| `min_programmes` | 8 | 节目数少于这个值的频道直接丢弃，避免显示成「无节目」 |
| `cctv_dash_alias` | true | 是否为 CCTV 数字频道生成 `CCTV-n` 别名 |
| `id_aliases` | 见配置 | 给指定频道额外输出别名 id，同时把别名写成第二个 `display-name`，解决 m3u 写全称/简称、播放器按 id 或显示名匹配都对不上的问题 |

凤凰中文、凤凰资讯、民视新闻这类片段，m3u 里可能写 `凤凰中文`，也可能写 `凤凰卫视中文台`，配置里各给了两三个别名 id，两种写法都能命中：

```json
"id_aliases": {
  "凤凰中文": ["凤凰中文台", "凤凰卫视中文台"],
  "凤凰资讯": ["凤凰资讯台", "凤凰卫视资讯台"],
  "民视新闻": ["民视新闻台"]
}
```

## 定时

`.github/workflows/epg.yml` 每天跑三次（北京时间 05:00 / 13:00 / 19:00），也可以手动 `workflow_dispatch`。改 Cron 时记得 GitHub 用的是 UTC。

`keepalive.yml` 每月提交一次时间戳，防止仓库 60 天无提交后 GitHub 自动停用定时任务。

## 本地跑一遍

```bash
python scripts/build_epg.py --out public
```

只依赖标准库。产物在 `public/`，用浏览器打开 `public/index.html` 就能看生成结果和各源状态。

## 已知限制

- 单次抓取失败会跳过该源，其余源照常生成；三个源全挂时不会覆盖上一次的发布结果
- 回看信息（`all.xml` 那种带往期节目的）没有合并，只保留文字节目表
- Pages 带宽软上限 100 GB/月，几百个设备每天拉一次几 MB 的文件完全够用
- 国内访问 `*.github.io` 时好时坏，机顶盒上如果经常超时，绑个自定义域名挂 Cloudflare 代理会稳定很多
