---
name: jianying-draft-kit
description: 在 Windows / macOS 本机分析剪映专业版草稿结构、素材引用和时间线，批量读写可继续编辑的原生对象。后台查看剪映多轨合成帧、检查文字遮挡和试排版，无需打开编辑窗口。用于剪映工程拆解、栏目样板复用、跨轨联动、独立换料、SRT 字幕与关键词高亮、花字贴纸、属性复制、裁剪与画布、组合和复合片段、关键帧、转场、局部马赛克、调色和音频编辑。
---

# 剪映草稿工具包（jianying-draft-kit）

适用于能在 Windows 或 macOS 本机运行 Python 的 AI 助手。以当前加载的 SKILL.md 所在目录为准，将示例中的 jianying.py 换成带引号的脚本绝对路径（jy.py 是同一入口的兼容别名），跨目录调用时对工程、素材和批次文件也使用绝对路径。Windows 推荐 64 位 Python 3.12（只有 py 启动器时用 py -3），macOS 用 python3（3.10 以上）。按用户的目标直接选操作，无需预热、测试、全盘扫描或打开剪映。基础操作按需读 [时间线、画面和音频](references/operations.md)。复用包装、导入字幕、查缓存、复制动作或编辑子草稿时读 [文字、资源与复合片段](references/packaging.md)。

- 草稿位置：Windows 在 `%LOCALAPPDATA%\JianyingPro\User Data\Projects\com.lveditor.draft`，macOS 在 `~/Movies/JianyingPro/User Data/Projects/com.lveditor.draft`。内容文件 Windows 叫 `draft_content.json`，Mac 12.x 叫 `draft_info.json`，多时间线工程在 `Timelines/<id>/` 下，两者都能直接读写；加密草稿自动解密回加密，不猜算法。多时间线工程的主时间线可能是空的新建时间线，`view` 返回的 `timelines` 列出全部时间线，用 `--timeline` 选有内容的。
- 跨机器拷来的工程（Windows ↔ macOS）里保留的是原机器的资源路径；`preview` 和 `inspect --check-files` 会自动换算到本机剪映目录、缓存目录和字体目录，只有本机没下载的资源才报缺。
- Windows 的草稿加解密用 `runtime/` 里的 6.8 版 videoeditor.dll，macOS 用纯 Python 实现，不需要任何二进制；两边密文格式相同，`JY_CRYPTO=pure` 可在 Windows 也强制走纯 Python。
- 后台预览用剪映自带的渲染组件：Windows 是版本目录里的 `bun.exe + videoeditor_addon.node`，macOS 只有**官网版** `VideoFusion-macOS.app/Contents/Frameworks` 带 `bun + videoeditor_addon.node`，Mac App Store 版没有，`preview` 会明确报错。可用 JIANYING_INSTALL 指定目录，JIANYING_USER_DATA 指定 User Data。

## 按需理解工程

- 优化视频时按问题取数。了解全局用 `python jianying.py view "工程目录"`。已知时间直接加 `--at 3.2` 或 `--start 2 --end 5`，已知片段直接加 `--seg ID`。三种查询独立可选，已明确的操作无需先查概览。多个问题用 [批量查询与关系定位](references/view.md) 的 `--batch -` 共用一次读取。
- `view` 的时段与时长用秒，带 `_us` 的字段及 `ops` 用整数微秒。时段不含终点，轨道从 0 开始。通过 `revision`、`timeline` 与 `inside` 识别同一层级的快照，跨调用用 `--if-revision` 防止误用旧结果。
- 需要完整文案、曲线、关键帧或原始参数用 `inspect --seg ID --detail`。按文件名查素材用 `inspect --filename 文件名`，查文件缺失才加 `--check-files`。`inspect` 返回时间使用微秒。复合片段用 `--kind compound` 定位，`--inside 片段ID` 进入可读取的子时间线。多时间线显式指定 `--timeline ID`。
- 区分显式组合、共享素材、样式相近和仅在时间上重合。出现 `group_conflict` 不推断联动。栏目复用时根据画面与上下文判断固定包装、可替换内容和时机锚点，未知逐字时间和未解析引用要标明。剪辑判断由当前助手完成。用户明确指定剪映官方 MCP 或剪映 Agent 时先核对该服务是否可用，不能把本地操作称作官方服务调用。

## 编辑

1. 复刻或试剪优先 `python jianying.py clone "源目录" "新目录"`，保留原稿。目标已打开就只读。先让剪映正常保存并返回首页，确认占用解除（目录里没有 `.locked`），重新读目标。不要删锁、强退或覆盖手工修改。
2. 通过 `python jianying.py api 函数名` 查参数。按需 `python jianying.py resources video_effect` 查资源。查本机花字或贴纸用 `resources text_effect --query 关键词` 或 `resources sticker --details`。使用剪映可选中、可调、可删除的对象。原生能力缺失时说明限制，不擅自用预渲染片段或贴图代替。
3. 将关联操作放在一个 UTF-8 JSON 数组中。用 `python jianying.py ops "工程目录" --ops "批次.json" --if-revision "检查时的revision"` 提交一次。可用 `--ops -` 从标准输入读入。高风险或关系不明的变更可先加 `--dry-run`。
4. 确认返回的 `saved`、`verified`、`backup` 和受影响对象。遇到冲突或中断先重读，避免重复添加。只在需要时按片段核对。不要把数据通过当作画面或试听通过。

## 画面和声音

- 判断原始素材内容用 `frame`。看最终多轨画面、检查字幕位置、文字相叠、花字、贴纸、遮挡及前后变化，优先用 `python jianying.py preview "工程目录" --at 1.1 4.5 7.5`。按实际时间选点，用当前客户端的看图工具读取返回的 PNG。没有看图能力时说明仅生成了预览，不能声称看过画面。无需用户截图或切换剪映前台。
- 试排版用 `preview ... --ops "批次.json" --if-revision 版本`，改动只在临时快照中生效。看过图后按任务决定是否提交。打开的草稿只读已保存版本。详见 [后台预览和验收](references/preview.md)。
- 合成帧用于画面判断。动态效果要检查连续时段，声音需试听。抽帧不能证明已全程遮住真人。遇到缺失资源、失败或未验证的效果应说明，不能拿源帧冒充合成帧。用户要求后台操作时，不自动拉起编辑器或抢焦点。默认留草稿，不导出成片、不上传、不发起付费任务。

## 依赖

- 视频音频探测和单帧取证用 ffprobe / ffmpeg：PATH 里没有时自动用剪映自带的（macOS 官网版在 `.app/Contents/Resources`）。图片导入和预览需要 Pillow（`python -m pip install Pillow`，没有 Pillow 时预览 PNG 用内置写入器）。
- 字体、花字、特效、音乐与素材由用户在本机准备。资源缓存目录 Windows 在 `%LOCALAPPDATA%\JianyingPro\User Data\Cache`，macOS 在 `~/Movies/JianyingPro/User Data/Cache`。
