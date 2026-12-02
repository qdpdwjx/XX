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
| 频道对照表 | `https://qdpdwjx.github.io/epg/channels.txt` |
| 生成状态 / 各源成败 | `https://qdpdwjx.github.io/epg/status.json` |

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

## 频道 id 规则

统一成「中文频道名」的大写无空格形式，这是国内 m3u 最常用的 `tvg-id` 写法：

- `CCTV1`、`CCTV5+`、`CCTV4K`
- `湖南卫视`、`东方卫视`、`凤凰中文`
- CCTV 数字频道额外生成 `CCTV-1` 这种带连字符的别名，两种写法都能匹配
- 名字里的「高清 / 超清 / HD」后缀会被去掉，`湖南卫视高清` → `湖南卫视`

对不上的频道，查 `channels.txt` 后把自己的 m3u 里 `tvg-id` 改成表里的 id，或者在 `aliases.json` 里加一条映射。

## 数据源

`sources.json` 里按 `priority` 排序，数字小的优先：同一个频道同一时段，优先源的节目会保留，后面的源只补空档。

默认启用三个：

| 源 | 说明 |
| --- | --- |
| 112114（Gitee 镜像） | 中文节目名干净，卫视覆盖好 |
| epg.pw 中国区 | 频道最多（700+），原始时区 `+0000`，脚本统一转 `+0800` |
| 51zmt（Gitee 镜像） | 央视/卫视时间准，补 112114 缺的时段 |

增删源只改 `sources.json`，`enabled` 置 `false` 即可停用；优先级靠 `priority` 调。加新源只要能返回 XMLTV 就行，不限定域名。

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
