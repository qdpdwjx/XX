# epg

多源合并的 XMLTV 节目单，用 GitHub Actions 定时抓取 + GitHub Pages 静态托管，给 TVBox / DIYP / TiviMate / Kodi 当 EPG 用。

不跑任何后端：脚本在 Actions 里跑，产物作为 Pages 构件发布，仓库里只有代码，不会有几百 MB 的历史堆积。



## 已知限制

- 单次抓取失败会跳过该源，其余源照常生成；三个源全挂时不会覆盖上一次的发布结果
- 回看信息（`all.xml` 那种带往期节目的）没有合并，只保留文字节目表
- Pages 带宽软上限 100 GB/月，几百个设备每天拉一次几 MB 的文件完全够用
- 国内访问 `*.github.io` 时好时坏，机顶盒上如果经常超时，绑个自定义域名挂 Cloudflare 代理会稳定很多
