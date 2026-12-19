# 拾映 · 抖音喜欢搜索与导出工具

把自己在抖音网页版「喜欢」和「收藏」中的作品链接保存到本机，之后可离线按**作品发布时间**查找视频和图文。支持 CSV、JSON 和纯文本。不会下载媒体，也不会执行点赞或取消点赞。

> 例如，想找去年发布、最近才点赞的视频，请按去年的日期筛选。程序只使用作品的 `create_time`，无法判断你在哪一天点赞或收藏。

![拾映搜索首页，使用虚构记录演示](preview.png)

## 搜索并定位喜欢的作品

Windows 用户请安装 Python 3.10+ 和 Edge，完整解压后双击 **start_search.bat**。首次启动会创建虚拟环境并安装 Playwright。已有记录库的用户可把备份副本放在项目的 `data/store.json` 下。没有记录时，点击「更新记录」并在独立窗口登录。

1. 输入 `2024年3月到2024年5月`、`2024-03-15` 或 `去年`，按回车。也可以点日历选择起止日。搜索使用本地记录库，包含首尾两天。
2. 点击**链接或「定位到喜欢」**。程序在抖音网页版的个人「喜欢」列表里查找相同作品 ID。确认目标卡片可见后，红框会显示约 18 秒。点卡片进入作品，即可在抖音页面继续浏览。程序不会替你点赞、取消点赞或点击播放。
3. 只想看单条作品时，点 **「打开作品」**，由默认浏览器直接打开。点击行内空白处可以选中记录，用「上一条」「下一条」在当前搜索结果中移动。

定位是逐屏查找。请保持抖音窗口打开，等待期间不要切换账号或标签。旧作品可能需要几分钟甚至更久，可以回到搜索窗口点击「停止查找」。若作品已不可用、已取消喜欢、网页改版或列表加载停滞，可能无法定位。未找到时不会将邻近作品当作结果。关闭搜索窗口也会关闭它启动的定位窗口。更新记录前请先关闭定位窗口。

搜索窗口只加载随程序提供的本地文件，不启动 HTTP 服务。搜索和筛选不向外发送查询。打开作品、在线定位和更新记录时会访问抖音。请勿把自己的记录库放入公开发布包。

已安装依赖时可指定记录库、独立浏览器配置和浏览器类型。

```powershell
python search.py --store data/store.json --profile-dir douyin_browser_profile --channel msedge
```

## 传统导出入口

需要 Python 3.10+（安装时加入 PATH）和 Microsoft Edge。请先解压整个项目。

1. 双击 **install_and_login.bat**。首次运行会在项目内建立 `.venv`，安装 Playwright 并打开 Edge。在浏览器中登录自己的抖音账号，按需关闭弹窗。
2. 等待终端打印导出目录。打开 `out/<本次运行时间>/likes.csv` 查看链接。先看 `summary.json` 的停止原因，确认是否读到末页。
3. 日常更新仍双击同一文件。已有记录时，程序遇到连续 40 条已知作品后停止，合并本次新增内容。没有历史记录时会继续向下读取。
4. 双击 **filter_by_date.bat**，输入起止日期，例如 `2025-03-01` 和 `2025-03-31`。任一端留空表示不限制。结果保存在新的子目录，不覆盖原导出。

桌面搜索和 Windows 在线脚本默认只读取「喜欢」。如需同时备份收藏，按下文运行命令，省略 `--skip-favorites`。已完成安装后，双击 **full_refresh.bat** 可从头读取喜欢列表，保留库中的历史作品。可选运行 `./create_shortcuts.ps1` 创建搜索、更新、筛选和结果目录快捷方式，同名快捷方式会跳过。

## 命令行

在项目根目录运行。下文的 `python` 指当前 Python 环境。如果用 Windows 脚本安装，在线命令可将它替换为 `.\.venv\Scripts\python.exe`。

### 已有记录库，直接查询

离线模式仅使用 Python 标准库。支持旧版 v0.2 的 version 1 记录库，默认路径为 `data/store.json`。迁移时建议保留旧库备份，先用 `--store` 指定文件检查结果。

```powershell
python douyin_export_enhanced.py --from-store --store data/store.json --start 2025-03-01 --end 2025-03-31 --formats csv,json
```

日期按北京时间（UTC+8）计算，包含起止日，纯日期结束值覆盖当天 23:59:59。也可传入 `--end "2025-03-31 16:30:00"`，精确到秒。筛选会跳过缺少发布时间的作品，同时在摘要中报告缺失数量。查询不会写回记录库。

### 首次在线备份与增量更新

```powershell
python -m pip install -r requirements.txt

# 从头读取喜欢和收藏
python douyin_export_enhanced.py

# 此后只更新喜欢，使用系统安装的 Chrome
python douyin_export_enhanced.py --channel chrome --incremental --skip-favorites
```

默认使用系统安装的 Edge 和独立的 `douyin_browser_profile/`。首次需要在窗口内登录。不同账号请使用不同的 `--profile-dir` 和 `--store`，避免混合记录。不要同时运行两个写入同一记录库的进程。

### 从分页缓存恢复

默认不保存接口响应。若希望在中断后恢复已读取的部分，可显式启用精简缓存。每次会新建子目录，终端会打印实际路径。

```powershell
python douyin_export_enhanced.py --skip-favorites --capture-api-dir captured_api

# 将目录替换为上一步打印的单次缓存路径。旧版缓存直接传包含 JSON 的目录。
python douyin_export_enhanced.py --from-capture captured_api/RUN_DIRECTORY --skip-favorites
```

精简缓存仅保留作品 ID、图文标记、发布时间和分页标记，仍然属于私人数据。恢复时按文件名顺序读取含 `favorite` 或 `collection` 等列表标记的分页文件。**增量缓存只包含这次读取到的部分。** 如需把缓存并入本地库，可在确认来源和账号后添加 `--save-store`。该选项不能与日期筛选一起使用，也不会删除旧记录。

## 如何解读结果

| 文件 | 内容 |
| --- | --- |
| `likes.csv`、`favorites.csv` | UTF-8 BOM，适合用 Excel 打开 |
| `likes.json`、`favorites.json` | 与 CSV 对应的结构化记录 |
| `likes.txt`、`favorites.txt` | 每行一个作品链接 |
| `summary.json` | 本次模式、各列表数量、缺失时间数量、停止原因、记录库是否更新 |
| `data/store.json` | 跨次累积的本地记录，独立于导出目录 |

CSV 和 JSON 中的 `url` 区分视频和图文，`time` 为作品发布时间，有时间时 `time_field` 为 `create_time`，`time_kind` 为 `publish`。序号 `order_earliest_to_latest` 保留筛选前的位置，可能不连续。首次采集按页面返回顺序反转，增量合并保留旧位置并追加新 ID。序号不能用来推算精确点赞时间。

**从头读取**导出这次页面返回的作品。**增量更新**在正常结束或达到重叠阈值后导出合并结果。**记录库**保留历史作品，取消点赞、删除或转为私密的链接仍可能在库中。需要当前列表快照时，请查看从头读取的导出文件。

| `stop_reason` | 含义和处理建议 |
| --- | --- |
| `end` | 列表返回了末页标记。只代表读到了末页，无法证明中间没有遗漏 |
| `overlap` | 已达到增量阈值。列表重排可能造成漏项，可定期从头读取 |
| `idle` / `limit` | 长时间没有新增或达到滚动上限，仅导出当前结果，整次不更新库。检查登录、弹窗、网络和页面变化 |
| `partial` / `absent` | 缓存未见末页或缺少该列表，缺少的列表不会导出 |
| `local` | 本地查询，完整性未知 |

仅当收到末页标记时，对应的 `likes_complete` 或 `favorites_complete` 才为真。本地查询为 `null`。在线带时间筛选时不会更新记录库。页面或接口改版可能导致读取失败，程序不会用不带时间的页面链接冒充完整结果。

## 其他选项

| 参数 | 用途 |
| --- | --- |
| `--output-dir DIR` | 指定新目录或空目录，默认在 `out/` 新建时间戳目录 |
| `--formats csv,json,txt` | 默认全部，始终另写摘要 |
| `--expected-likes N` / `--expected-favorites N` | 写入前校验筛选后的数量 |
| `--incremental-overlap N` | 连续已知作品阈值，默认 40 |
| `--pause-ms N` | 每次滚动前等待毫秒数，默认 1200 |
| `--max-idle-scrolls N` / `--max-scrolls N` | 默认连续 12 次无新增停止，每个列表最多 5000 轮 |
| `--headless` | 已保存登录状态时可尝试无窗口运行 |
| `--no-gui` / `--timestamp-field create_time` | 兼容旧命令，默认无保存弹窗，只使用发布时间 |

运行 `python douyin_export_enhanced.py --help` 查看参数。退出码 0 表示命令完成，1 表示输入或运行错误，2 表示参数或数量校验失败，3 表示筛选时整组作品缺少时间，4 表示在线采集未能确认结束，130 表示用户中断。

## 隐私与使用范围

- 仅用于备份自己有权访问的数据，遵守平台规则。请勿高频重复采集。
- 浏览器配置可能含登录凭据。记录库、导出文件和分页缓存会暴露个人兴趣，请勿上传、共享或附在公开 Issue 中。反馈问题时请使用虚构记录，并遮盖截图中的身份信息和路径。
- 仓库采用 Git 文件白名单。它不能阻止强制添加文件、复制私人数据到源码或手动打包整个工作目录。分享源码时使用 `git archive`。
- 本工具不需要填写密码、Cookie 或 API 密钥。登录在抖音网页中完成。

## 测试和许可

```powershell
python -m unittest discover -s tests -v
```

默认跳过浏览器测试。安装 Playwright 后可设置 PowerShell 环境变量 `$env:TEST_BROWSER = "msedge"` 再运行同一命令。浏览器测试使用虚构页面和模拟分页响应，不需要账号。

早期版本参考了 [jhuiwery/douyin-liked-favorites-exporter](https://github.com/jhuiwery/douyin-liked-favorites-exporter)。感谢原作者提供思路。本仓库重新实现了采集、存储与导出逻辑，采用 [MIT 许可证](LICENSE)。许可仅适用于本仓库发布的代码和文档，不涵盖上游代码、平台数据或作品内容。
