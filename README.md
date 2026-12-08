# 在线收音机 — MyGo Music 插件

把 [云听 radio.cn](https://www.radio.cn/pc-portal/erji/radioStation.html) 与 [喜马拉雅电台](https://www.ximalaya.com/radio) 的直播电台接进 [MyGo Music](https://github.com/egoist/mygo-music)：合并后 **1200+ 个电台**（实测 1240，动态增减）、按同分类合并（云听 10 类原样保留 + 新增「其他」，文艺/曲艺/都市→综艺，旅游/方言/外语/综合/体育/其他→其他）、**同名电台以云听为准**、按地区/类型浏览、名称与正在直播节目搜索、云听今日节目回听，直播在播放器中持续播放。喜马拉雅只合并直播电台，不合并其节目回听；**无地区归属的纯网络台不收录，地区页不附国家台**（v1.4.0，见 1.7）。目录**缓存在本地、启动零等待读取、后台静默更新**（见 6.1）。**v1.5.0 修复地方台/喜马拉雅台一直缓冲的问题**：桥内用自带 ffmpeg 把 22050 Hz 直播流重采样为播放器可播的 44100 Hz（见 5.3）。

> **仓库**：https://github.com/andy8401/mygo-music-cnradio
> **一键安装**（桌面端点开会唤起 MyGo Music）：`mygo-music://install-plugin?repo=andy8401/mygo-music-cnradio`
> 仓库已带 topic `mygo-music-plugin`，可被[官方插件目录](https://mygo-music.egoist.dev/plugins)收录。

---

## 一、网页分析

### 1.1 页面性质

`radioStation.html` 是云听 PC 门户的「电台直播」页。HTML 只有骨架（地区、类型、日期、节目单容器），**所有数据由 jQuery 动态拉取**，核心在三个文件里：

| 文件 | 作用 |
| --- | --- |
| `js/api.js?062` | API 网关地址、header、MD5 签名、9 个接口的路径表、全局 `request()` |
| `erji/radioStation.html` | 页面逻辑：`getRadioList` / `getRadioProvinceList` / `getRadioCategoryList` / `getListenBackList` / `getProgramList` |
| `js/hiradio.min.js?111` | 播放器（HLS 播放），与本插件无关 |

页面默认只渲染 19 个国家台（`getRadioList()` 无参数）。地区/类型切换只是换一组筛选参数重新请求同一个接口。

### 1.2 网关与接口

单体服务网关：`https://ytmsout.radio.cn`（`api.js` 的 `msApi`；`uType=0`，所以不走 `ytapi.radio.cn/ytsrv/srv`）。

| 页面函数 | 路径 | 方法 | 参数 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `getRadioProvinceList` | `/web/appProvince/list/all` | GET | — | 32 个 `{provinceName, provinceCode}`，含「国家 0」与「新疆兵团 660000」 |
| `getRadioCategoryList` | `/web/appCategory/list/all` | GET | — | 10 个 `{id, categoryName}`：全部/热门/新闻/财经/生活/交通/综艺/音乐/故事/民族 |
| `getRadioList` | `/web/appBroadcast/list` | GET | `categoryId`, `provinceCode` | 电台数组，**含直播流地址** |
| `getListenBackList` | `/web/appBroadcast/listenbackList` | GET | `provinceCode` | 19 个可回听频道 `{id, broadcastName}` |
| `getProgramList` | `/web/appProgram/listByDate` | GET | `date`, `broadcastId` | 节目数组，含 `.m4a` 回听直链 |

响应统一为 `{"code":0,"message":"SUCCESS","data":[...]}`。

### 1.3 请求签名（本插件已复现）

`api.js` 中固定密钥 `key = f0fc4c668392f9f9a447e48584c214ee`。每个 GET 带两个 header：

```
timestamp = <毫秒时间戳>
sign      = UPPER( MD5( 参数按 key 升序拼成 "k=v&k=v" + "&timestamp=" + timestamp + "&key=" + key ) )
```

固定 header：`Content-Type: application/json`、`equipmentId: 0000`、`platformCode: WEB`（另加 Referer/UA 更稳）。
无参数时签名串就是 `timestamp=<ms>&key=<固定key>`。
本插件直接用官方 host API `host.crypto.md5()`（返回小写 hex）再 `.toUpperCase()`，不需要自己实现 MD5。

> 注意：单参数请求在原页面会把值追加到路径末尾（`/web/appBroadcast/listenbackList/`）；实测以 query 形式 `?provinceCode=` 同样返回 `code:0`，本插件统一用 query。

### 1.4 电台数据字段与插件映射

| 接口字段 | 含义 | 插件用途 |
| --- | --- | --- |
| <mark>**contentId**</mark> | 电台 ID | `Station.id = live:<contentId>`，回听的 `broadcastId` 同号 |
| `title` | 电台名 | `Station.name` / `Track.name` |
| `subtitle` | 正在直播的节目名 | `Station.description`，搜索也匹配它 |
| `image` | 台标，HTTPS `ytmedia.radio.cn` | `imageUrl` |
| <mark>**playUrlMulti** / **mp3PlayUrlHigh**</mark> | 高码率 HLS `m3u8` | 直播高画质源 |
| `mp3PlayUrlLow` / `playUrlLow` | 低码率 HLS `m3u8` | 直播低码率源 |
| — | `provinceCode` 不在返回体里 | 插件在遍历省份时自行记录，供 `stream()` 重新定位 |

<mark>**所有直播流都是 HLS**</mark>：`http://ytcast2.radio.cn/110/radios/40639/index_40639.m3u8?type=1&key=<动态签名>&time=<动态时间戳>`，playlist 指向 10 秒一个的 `.ts` 分片。
`key`/`time` **每次请求都变**，所以插件从不缓存流地址，每次播放重新请求该电台所属地区的列表。
回听则是 `https://ytrecordbroadcast.radio.cn/echo/.../xxx.m4a?...`，是普通 `.m4a` 文件，实测 `Range` 请求返回 `206 / audio/x-m4a / ftyp M4A`。

### 1.5 实测数据规模（2026-11-13）

| 项目 | 结果 | 获取方式 |
| --- | --- | --- |
| 地区 | 32 | `appProvince/list/all` |
| 类型 | 10 | `appCategory/list/all` |
| 页面默认电台 | 19（国家台） | `getRadioList()` 无参 |
| 云听全量去重电台 | 979（2026-11-13 实测；2026-12-08 复测约 1011，动态增减） | 遍历 32 个 `provinceCode` + 10 个 `categoryId` 后按 `contentId` 去重 |
| 喜马拉雅电台 / 净新增 | 530 / 229 | 遍历 15 个分类去重，同名以云听为准；无地区归属的 9 个网络台不收录（v1.4.0） |
| <mark>**合并后总电台**</mark> | <mark>**1240**</mark> | 2026-12-08 实测：云听全量 + 喜马拉雅净增 229（见 1.7） |
| 可回听频道 | 19（仅云听） | `listenbackList` |
| 中国之声单日节目 | 13–23（按日期变化） | `listByDate` |

### 1.6 北京地区到底有多少频道

| 核实方式 | 结果 |
| --- | --- |
| 网页「地区 → 北京」触发的 `getRadioList(0, 110000)` | **5 个**：北京城市广播副中心之声、北京交通广播、北京音乐广播、大兴人民广播电台、北京969经典调频 |
| 10 个类别 × `provinceCode=110000` 去重 | 仍是 5 个，无新增 |
| 云听 979 个电台中名称含「北京」 | 4 个（另 1 个「大兴人民广播电台」在北京分组内） |
| `place_id` / `areaCode` / `pageNum` / `pageSize` / `limit` 等隐藏参数 | 均不改变结果（未知参数被忽略，回退成 19 个国家台） |
| 无头 Edge 渲染页面 | 地区列表 32 项，确认北京 code = `110000` |

**结论**：云听网页版本身对北京只收录 5 个本地直播频道，不是插件漏采。v1.1.0 起「按地区 → 北京」曾额外分组列出 19 个全国台；**v1.4.0 起取消该附加，地区页只显示本地区电台**。v1.2.0 合并喜马拉雅后，北京地区本地台增至 12 个（云听 5 + 去重后的喜马拉雅新增）。

### 1.7 喜马拉雅数据源与合并规则（v1.2.0）

从 [喜马拉雅电台页](https://www.ximalaya.com/radio) 逆向出的接口（无需签名，iPhone UA + Referer 即可）：

| 用途 | 接口 | 参数 |
| --- | --- | --- |
| 分类/地区字典 | `https://m.ximalaya.com/radio-first-page-app/homePage` | — |
| 电台目录 | `https://m.ximalaya.com/radio-first-page-app/search` | `categoryId`, `locationId`, `locationTypeId=0`, `pageNum`, `pageSize` |
| 电台详情/最新流地址 | `https://live.ximalaya.com/live-web/v1/radio` | `radioId` |

**合并规则**（严格按需求）：

| 项 | 规则 |
| --- | --- |
| 合并范围 | **只合并直播电台**，不合并喜马拉雅的节目回听；「节目回听」页仍只有云听 19 个频道 |
| 分类 | 云听 10 类原样保留；喜马拉雅新闻/音乐/交通/经济/生活台并入云听同名类；文艺/曲艺/都市→综艺；旅游/方言/外语/综合/体育/其他→新增「其他」 |
| 同名去重 | 名称归一化（去「广播/电台/频率/频道/之声」等后缀与标点）后，**同名一律用云听条目**，喜马拉雅副本丢弃 |
| 地区 | 用 `search?locationId=<行政区划码>` 建立电台→省份归属，**翻完所有分页**（江苏 68、浙江 44、山东 42、河南 40、广东 39、四川 32 均 >1 页），喜马拉雅新台进入对应地区页 |
| 网络台不收录 | v1.4.0：所有地区页都查不到归属的**纯网络台直接丢弃**（实测 9 个，如 AsiaFM 系列），不进入任何分类或「国家台」 |
| 国家台 | 只保留云听 19 个真国家台；地区页不再附加全国台（v1.4.0） |
| ID 隔离 | 云听 `live:<id>`、喜马拉雅 `xm:<id>`，互不冲突；`stationNext()` 生成唯一实例 id 保证直播续播 |
| 流地址 | 每次播放重新请求详情接口取最新地址，不缓存；喜马拉雅 `aac24`/`aac64` 分片是裸 ADTS |

**实测数据（2026-11-20）**：

| 项目 | 结果 |
| --- | --- |
| 云听电台 | 动态增减（见 1.5） |
| 喜马拉雅电台 | 530（遍历 15 个分类去重） |
| 同名重合（用云听） | 286 |
| 无地区归属网络台（不收录） | <mark>**9**</mark> |
| 喜马拉雅净新增 | <mark>**229**</mark> |
| 合并后总数（2026-12-08 实测） | <mark>**1240**</mark> |
| 新增「其他」分类 | 85 个电台 |
| 国家台 | 19（全部云听，无喜马拉雅/网络台） |
| 北京地区本地台 | 5（云听）→ 12（合并后，地区页不附全国台） |

**转流差异**：云听直播是 HLS→MPEG-TS（首字节 `0x47`），bridge 需剥 188 字节 TS 头；喜马拉雅 `aac*` 源分片本身就是裸 ADTS（首字节 `0xFF F1`，实测 `fff15c80…`），bridge 用 `--mode aac` 直接拼接帧、不剥 TS 头。两条路径最终都在 `127.0.0.1:<port>/live.aac` 输出播放器可解码的 ADTS 流。

---

## 二、为什么需要「转流桥」

MyGo Music 是纯 Go 解码，插件的 `stream()` 只能返回 `{url, type}`，`type` 仅支持 `mp3 / flac / ogg / wav / m4a / aac`（见官方 `internal/music/music.go:249` 与 README）。其中 `aac` 指 **ADTS 帧流**：`internal/player/adts.go` 的 `adtsHeader()` 要求流的第 0 字节就是 `FF F1/F9`，否则直接报 `aac: not an ADTS stream`。

云听直播给的是 `m3u8` → `.ts` 分片（分片首字节 `47 40 ...`，MPEG-TS 包），因此**不能把 m3u8 直接交给播放器**。

插件的解决办法：`bridge.py`（Python 3 标准库，无第三方依赖）拉 HLS playlist，在 `127.0.0.1:<port>/live.aac` 上输出一条**永不结束**的 ADTS 流；`stream()` 返回这个本地地址，播放器边下边播。两种模式：

- **云听**（`--mode ts`）：分片是 MPEG-TS（首字节 `0x47`），剥掉 188 字节 TS 包头后抽出完整 ADTS 帧。
- **喜马拉雅**（`--mode aac`）：`aac*` 分片本身就是裸 ADTS（首字节 `0xFF F1`），直接拼接帧、不剥 TS 头。

**v1.5.0 起**，桥在抽出 ADTS 帧后会探测采样率：发现是 **22050 Hz**（云听地方台、喜马拉雅台全是这个）就用随插件附带的 `ffmpeg.exe` 流式重采样为 **44100 Hz / 双声道**再推送——MyGo 播放器在这台机器上只对 44100 Hz 的直播流起播，22050 Hz 会一直缓冲（根因见 5.3）。44100 Hz 的国家台直接透传、不转码。也支持用 ffmpeg 完成纯转封装（可不重采样，`bridge` 设为 `ffmpeg`）。

```
电台卡片 → stationNext() → stream()
   ├─ 云听直播：签名 API → m3u8(TS) → bridge.py --mode ts ─┐
   ├─ 喜马拉雅直播：详情 API → m3u8(aac) → bridge.py --mode aac ─┤
   │       └─ 22050 Hz → ffmpeg 重采样 → 44100 Hz ─┤
   │                                               ├→ http://127.0.0.1:PORT/live.aac (aac, 44100 Hz)
   └─ 回听：listByDate → https://...m4a → 直连播放 (type: m4a, 无需桥)
```

---

## 三、文件清单

| 文件 | 作用 |
| --- | --- |
| `plugin.json` | 清单：权限、设置、侧栏导航、请求头 |
| `index.js` | 全部插件能力：签名请求、目录缓存 + 后台静默刷新、home/browse/search/stations/stationNext/stream |
| `bridge.py` | HLS→ADTS 本地转流桥（Python 3 标准库，`--mode ts` 云听 / `--mode aac` 喜马拉雅；22050→44100 重采样） |
| `ffmpeg.zip` | 随插件附带的 ffmpeg（仅 Windows，压缩包约 37 MB / 解压 105 MB）：把 22050 Hz 直播流重采样为播放器可播的 44100 Hz。桥首次运行时自动解压为 `ffmpeg.exe`（已 gitignore）；以 zip 提交是因为 GitHub 拒绝单文件超过 100 MB。缺失时自动回退到 PATH 或 `imageio-ffmpeg`。非 Windows 用户可装系统 ffmpeg 或 `pip install imageio-ffmpeg` |
| `locales/zh-CN.json` | 中文翻译 |

导出的函数（未导出的能力 MyGo Music 会自动隐藏对应界面）：

| 函数 | 返回 | 说明 |
| --- | --- | --- |
| `stations()` | `[Station]` | 1200+ 个电台（实测 1240，动态增减；云听全量 + 喜马拉雅净增 229） |
| `home()` | `Browse` | 国家台、热门、地区/类型入口、回听入口 |
| `browse({page})` | `Browse` | `regions` / `categories` / `refresh` / `region:<code>` / `cat:<id>` / `replay` / `playback:<id>` / `all`；地区页只列本地区电台（v1.4.0 起不附全国台） |
| `search({query,kind,offset})` | `{tracks, more}` | 匹配台名、正在直播节目、地区 |
| `suggest({query})` | `[string]` | 台名前缀建议 |
| `stationNext({id})` | `[Track]` | 每次生成唯一 track id，流断了自动续播 |
| `stream({id,quality})` | `Stream` | 直播走桥，回听走 m4a |
| `setSetting({key,value})` | — | 设置变化时重启桥 |

---

## 四、安装

1. **准备运行时**：安装 Python 3（命令为 `python3` / `python` / `py` 之一）**或** ffmpeg，且可在 PATH 中调用。macOS/Linux 通常自带 Python 3；Windows 装官方 Python 即可。
2. **导入插件**（任选其一）：
   - **GitHub（推荐）**：设置 → 插件 → + → 从 GitHub 安装，填 `andy8401/mygo-music-cnradio`；或点 [一键安装](mygo-music://install-plugin?repo=andy8401/mygo-music-cnradio)。
   - **本地**：选择本文件夹，或用 `mygo-music-cnradio.zip`（zip 根目录即 `plugin.json`）导入。
3. **授权**：首次安装会列出权限，需要允许
   - `network`：`*.radio.cn`、`*.ximalaya.com`、`*.xmcdn.com`、`127.0.0.1`、`localhost`
   - `process`：`python3` / `python` / `py` / `ffmpeg`（用于启动本地转流桥）
4. 侧栏出现「云听首页 / 全部电台 / 按地区 / 按类型 / 节目回听」，点电台即播。「按地区」「按类型」页顶部有「刷新频道目录」，可强制重建目录并显示拉取失败的地区码。更新到 v1.2.0 后插件标题为「云听 + 喜马拉雅电台」，授权列表会新增喜马拉雅域名（属新增网络权限，客户端会再次询问）。

> `process` 权限只接受**命令名**。若你的 Python 命令不在上述三个名字里，请把可执行程序以这三个名字之一放到 PATH（不要填绝对路径，绝对路径不在已声明的权限内）。

### 设置项

| key | 默认 | 说明 |
| --- | --- | --- |
| `bridge` | `auto` | `auto`（先 Python 桥再 ffmpeg）/ `python` / `ffmpeg` / `direct`（把 m3u8 直接给播放器，仅调试，会解码失败） |
| `pythonCmd` | 空 | 填 `python3` / `python` / `py`，留空依次尝试 |
| `ffmpegCmd` | 空 | 一般填 `ffmpeg` |
| `quality` | `high` | `high` 用 playUrlMulti / mp3PlayUrlHigh，`low` 用低码率源 |

---

## 五、验证记录（本机实测，2026-11-13）

| # | 检查 | 结果 |
| --- | --- | --- |
| 1 | 三个目录接口带签名 GET | 全部 `HTTP 200 / code:0` |
| 2 | 遍历 32 地区 + 10 类型 | 首轮去重后 **920** 个电台；后续复测 **937**（目录动态增减，非固定值） |
| 3 | 回听 `m4a` 直链 | `HTTP 206`，`audio/x-m4a`，文件头 `ftypM4A` |
| 4 | HLS playlist | `HTTP 200`，`#EXT-X-TARGETDURATION:10`，5 个 `.ts` 分片 |
| 5 | 分片首字节 | `47 40 11 1d ...`（MPEG-TS，非 ADTS）→ 证实必须转封装 |
| 6 | `verify_bridge.py` | `/health = cnradio-bridge-ok`；`/live.aac` 6 秒收 122880 字节，解析出 **216 个完整 ADTS 帧**，44100 Hz，`fff15080…` |
| 7 | `node --check index.js` / `py_compile bridge.py` / 两个 JSON | 全部通过 |
| 8 | `harness.mjs` v1.0.0（模拟 MyGo host） | 13 项 ALL PASS，`live.aac` 输出 `fff15080459ffc21` |
| 9 | `harness.mjs` v1.1.0（18 项，含限流回归） | ALL PASS：937 电台、北京页 5+19、刷新页 33 入口、瞬时/持续 503 回退 |
| 10 | 高频请求观察 | `listenbackList` 返回 `503 Service Temporarily Unavailable`，证实云端存在限流 |
| 11 | `harness.mjs` v1.2.0（22 项，含喜马拉雅合并） | ALL PASS：1230 电台（含 251 喜马拉雅）、无重名、11 个分类含「其他」(99 台)、北京页 12+19、云听/喜马拉雅 ADTS、瞬时/持续 503 回退 |
| 12 | `harness.mjs` v1.3.0（25 项，含本地缓存） | ALL PASS：缓存二次读取 `fetch delta=0`、后台定时器已排程、隔离实例实测缓存自动静默更新（`at` 更新、`fetch+104`）；其余 22 项沿用 |
| 13 | `harness.mjs` v1.4.0（26 项，含地区修正） | **ALL PASS**：1240 电台（喜马拉雅 229）、国家台仅 19 个云听台且 `xm=0`、丢弃网络台 9 个、北京地区页 sections=1 且无附加全国台；瞬时/持续 503 回退、缓存与后台刷新沿用 |
| 14 | `bridge.py` 重采样离线验证（v1.5.0） | 喜马拉雅 22050 流（513 KB / 1356 帧）经 ffmpeg 管线输出 **528 KB / 2711 帧全 44100 Hz**、`fff15080`、0 坏字节，与国家台可播格式一致 |
| 15 | `harness.mjs` v1.5.0（26 项，含重采样） | **ALL PASS**：live/喜马拉雅 ADTS 头变为 `fff15080`（44100，重采样生效），其余 26 项沿用 |

### 5.1 地区完整性与限流修复（v1.1.0）

- **根因**：v1.0.0 首次加载用 `Promise.all` 同时发 32 个省 + 10 个类别请求；云端限流时某个地区返回 503，被 `catch` 吞成空数组，而这个「缺一截」的目录还会被缓存 30 分钟。表现就是某个地区频道数不对。
- **修复**：每批 3 个请求、批间 180ms；失败按 300ms / 1200ms 退避重试 2 次；失败地区从上次完整目录回填；不完整目录只缓存 60 秒且不覆盖完整缓存；刷新页列出失败地区码。
- **手动刷新**：侧栏「按地区 → 刷新频道目录」，或打开 `page: refresh`。

### 5.2 国家台混入地方台与网络台（v1.4.0）

- **现象**：「国家台」分组出现扬州音乐广播、常州新闻广播、AsiaFM 等明显不是国家级的地方台/网络台。
- **根因**：`mergeXimalaya()` 建立电台→省份归属时用 `search?locationId=<省码>&pageNum=1&pageSize=30` 只取第一页。江苏 68、浙江 44、山东 42、河南 40、广东 39、四川 32 都超过一页，共 **48 个**真实地方台拿不到归属；加上 **9 个**全量地域表也查不到的纯网络台，按 `regionCode || "0"` 兜底全部落进 `regionIds["0"]`（国家台），实测 76 个里只有 19 个是真国家台。
- **修复**：省份归属翻完所有分页（`XM_MAX_PAGES`，同电台目录分页逻辑）；地域表查不到的台直接丢弃、不收录；`browse(region:<code>)` 不再追加 19 个全国台。修复后国家台 = **19**（全部云听），网络台丢弃 **9** 个，总量 1249 → 1240。
- **验证**：独立探针 `analyze-national.mjs` / `analyze-xm-split.mjs` 取证；`harness.mjs` v1.4.0 新增断言「国家台无喜马拉雅台」与「北京页 sections=1」。

### 5.3 地方台/喜马拉雅台一直缓冲（v1.5.0）

- **现象**：只有国家台能播，云听地方台与全部喜马拉雅台一直缓冲、不出声；播放器队列反复 `stationNext` 续播（`~1/~2…`）。
- **取证**（研究目录只读探针 `analyze-stream.mjs` / `analyze-stream-long.mjs` / `analyze-rates.mjs`，以及直接解析播放器 `.part` 缓存）：
  - 三类电台的流都是**干净完整的 ADTS**，逐帧扫描 0 坏字节；桥无断流（地方台连续 24s 稳定 60KB/3s），排除帧质量、断流、m3u8 坏缓存。
  - 唯一系统性差异是**采样率**：国家台 `fff15080` = **44100 Hz**，能播、`.part` 持续增长到 19.5 MB；地方台 `fff15c40` = 22050 Hz、喜马拉雅 `fff15c80` = 22050 Hz，都卡在几百 KB 反复续播。
  - 逐台穷举所有 URL 字段，**没有 44100 Hz 的备用流可切**；go-aac 官方虽有 22050 测试样本，但本机 MyGo 播放器实测只对 44100 Hz 直播流起播。
- **修复**：`bridge.py` 抽出 ADTS 帧后探测首帧采样率，`< 44100` 时启动随插件附带的 `ffmpeg.exe` 流式重采样为 **44100 Hz / 双声道**（`-ar 44100 -ac 2 -c:a aac -b:a 64k -f adts`），用独立读线程避免管道死锁；44100 Hz 流直接透传。ffmpeg 按「`--ffmpeg` 显式参数 → 插件目录 → `imageio-ffmpeg` → PATH」顺序查找，缺失时不重采样、行为退回 v1.4.0。
- **验证**：离线把喜马拉雅 22050 流喂给重采样管线，输出 2711 帧全 44100、`fff15080`、0 坏字节，与国家台可播格式逐字节一致；`harness.mjs` v1.5.0 26 项 ALL PASS。

---

## 六、限制与注意

- **直播依赖 Python 3**：回听（m4a）不需要任何外部程序，开箱即播。没装 Python 时点直播会提示 `setup`，请在设置里配置。Windows 用户随插件自带 `ffmpeg.zip`（37 MB，首次播放自动解压出 ffmpeg.exe）；macOS/Linux 需自装 ffmpeg 或 `pip install imageio-ffmpeg`，否则 22050 Hz 的地方台/喜马拉雅台可能仍无法起播。
- **重采样增加约 2–3 秒首播延迟**：ffmpeg 启动与 AAC 编码缓冲所致；44100 Hz 国家台无此延迟。
- 直播延迟约 10–20 秒（HLS 分片 + 桥的节流），属正常现象。
- 流地址的 `key/time` 有时效，插件每次播放都重新签名取新地址；切台会重启桥，同一电台复用桥。
- `direct` 模式仅用于确认 HLS 与播放器的不兼容，正常收听不要用。
- 插件只请求公开的目录/流接口，目录缓存在本地（详见 6.1）；请仅作个人学习与自用，遵守站点服务条款，不要高频轮询或分发流地址。

### 6.1 本地缓存与静默更新（v1.3.0）

电台目录持久化在 `host.storage`（插件数据目录的 `storage.json`），跨应用重启保留。策略如下：

| 场景 | 行为 |
| --- | --- |
| 启动/打开页面 | **优先读本地缓存**，只要有可用目录就立即返回，**零网络请求、零等待** |
| 缓存不存在 | 才同步拉取两站全量目录并写入缓存（首次构建需数秒） |
| 缓存存在时 | 首次读取后延时 **20 秒**在后台静默重建一次；残缺缓存延时 5 秒优先修复 |
| 后台更新频率 | 每个 TTL（30 分钟）最多一次；失败静默忽略并保留旧缓存，不打扰用户 |
| 手动刷新 | 各页顶部「刷新频道目录」强制重建，与后台更新互斥（复用进行中的构建） |
| 直播流地址 | **永不缓存**，每次播放重新签名取最新地址（与目录缓存无关） |

可行性依据：MyGo Music 复用同一个插件 VM（`internal/plugin/plugin.go` 的 `p.running()`），事件循环在调用之间保持存活，因此模块级 `setTimeout` 能跨 `home()`/`stations()` 触发——后台刷新就是靠这个定时器实现的，无需宿主额外权限。

> 注意：宿主没有「通知界面刷新」的 API，所以后台更新完成后**当前已打开的页面不会立刻重绘**；新目录在下次进入或翻页时生效。

验证（harness v1.3.0，25 项 ALL PASS）：缓存二次读取 `fetch delta=0`；后台定时器已排程；隔离实例实测无任何前台调用时缓存 `at` 自动从 `1795141449856` 更新到 `1795141474661`（`fetch+104`）。

---

## 七、发布与更新

- 仓库：`https://github.com/andy8401/mygo-music-cnradio`，`plugin.json` 位于仓库根目录，MyGo Music 可直接安装。
- 没有 Release 时，客户端取默认分支最新一次提交；打 tag 或推送新提交即视为新版本（新增权限会再次询问用户）。
- 仓库已设置 topic `mygo-music-plugin`（另有 `mygo-music` / `radio` / `internet-radio` / `cnradio`），可被[官方插件目录](https://mygo-music.egoist.dev/plugins)收录。
- 插件版本号写在 `plugin.json` 的 `version`，当前 **`1.5.0`**。

### 7.1 版本记录

| 版本 | 内容 |
| --- | --- |
| `1.0.0` | 首次发布：签名接口复现、930+ 电台目录、按地区/类型浏览、搜索、节目回听、HLS→ADTS 本地转流桥。 |
| `1.1.0` | 修复云端限流导致的**地区频道缺失**：分批请求 + 重试退避、失败地区从上次完整目录回填、残缺目录短 TTL；新增「刷新频道目录」页；地区页额外分组列出 19 个全国台。 |
| `1.2.0` | **合并喜马拉雅电台**：同名以云听为准，云听 10 类原样保留 + 新增「其他」；只合并直播电台（回听仍仅云听）；ID 加 `xm:` 前缀隔离；`bridge.py` 增加 `--mode aac` 直拼裸 ADTS；总量 930+ → 1230+。 |
| `1.3.0` | **本地缓存 + 静默更新**：启动优先读缓存（零等待/零请求），缓存不存在才同步初始化；首次命中后延时 20s 后台静默重建，每 30 分钟最多一次，失败保留旧缓存；手动刷新与后台更新互斥。 |
| `1.4.0` | **修正国家台与地区页**：喜马拉雅省份归属翻完所有分页（48 个地方台归位）；无地区归属的 9 个纯网络台不收录；国家台只留云听 19 个；地区页不再附加全国台。总量 1249 → 1240。 |
| `1.5.0` | **修复地方台/喜马拉雅台一直缓冲**：根因是这些台为 22050 Hz，本机 MyGo 播放器只对 44100 Hz 直播流起播；`bridge.py` 用随插件附带的 ffmpeg 把 22050→44100 重采样后推送，国家台（44100）透传。 |
