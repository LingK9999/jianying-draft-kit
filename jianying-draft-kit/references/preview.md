# 后台查看剪映合成画面

判断字幕重叠、文字位置、花字、遮挡、构图、转场和复合片段时用 `preview`。在 Windows / macOS 本机启动短时、无窗口、静音的剪映渲染进程（剪映自带的 bun + videoeditor_addon.node）。无需剪映主窗口、模拟点击、桌面截图、播放、上传或导出成片。只读已保存的时间线，写出预览 PNG。临时渲染目录结束时清理，默认的输出 PNG 保留在系统临时目录。macOS 只有剪映**官网版**（VideoFusion-macOS.app）带渲染组件，Mac App Store 版会报"没有后台渲染组件"，其余读写功能不受影响。

## 选择时间和查看图片

从 Skill 目录运行，或将 jianying.py 替换为其绝对路径。先用 inspect 确认目标、时间范围和版本。取少量有代表性的帧，同一批复用渲染进程。

```powershell
# macOS 把 python 换成 python3，下同
python -X utf8 jianying.py preview "工程目录" --at 1.1 4.5 7.5
python -X utf8 jianying.py preview "工程目录" --at 4.5 --output "D:/审片/标题检查.png" --max-edge 1920
```

- `--at` 一次传 1–24 个秒数，起点含零、终点不含，按当前画面所在帧的起点采样。时间均相对所选顶层时间线。多时间线传 `--timeline ID`，内层标题是否叠到外层文案要从顶层查看。
- `--output` 可省略。单帧可用全新 PNG 路径，多帧用新目录，输出放在工程外。长边默认最多 1280，支持 64–1920，短边上限 1080，不放大小画布。渲染进程默认超时 60 秒，必要时用 `--timeout` 调整。
- 成功返回 `view=native_composite`、`composited=true` 和 `frames`。每项有请求时刻 at_us、帧起点 sampled_us、渲染时间 rendered_us 与图片绝对路径 output。**Agent 必须实际读取 output 图片再判断画面**。检查标题时选入场结束、中段、临近退场及与其他文字共存的帧，必要时提高分辨率或补取前后帧。只需查看素材原图时使用 frame。
- `issues` 报告选中范围引用的部分缺失素材、字体和效果路径。临近转场会额外检查相邻片段，复合片段会检查其子素材。存在问题时标明画面可能缺失或字体回退。空列表也不能保证所有剪映资源已生效。
- 工程是从另一台机器拷来的（Windows ↔ macOS 互拷、换过用户名或剪映版本）时，效果、字体、动画路径会自动换算到本机的剪映安装目录、`Cache/effect/<resource_id>` 和字体目录再检查；只有本机确实没下载的资源才报 `missing` / `unresolved`，在剪映里给任意片段加一次该效果即可缓存。
- 不会切换工程或抢夺鼠标键盘，渲染会短暂使用 CPU、GPU 和磁盘。只用可信的本机工程及已缓存资源。预览图可能含客户画面，不要发布或上传。

## 不写入草稿的试排版

把原计划提交的操作数组直接传给预览。可以用同一个时间点试几组位置，对照查看；需要正式修改时遵守目标已关闭和版本一致的写入规则。

```powershell
python -X utf8 jianying.py preview "工程目录" --at 4.5 --ops "改字试排.json" --if-revision "原版本"
```

`--ops -` 可从标准输入读。结果 `snapshot=proposed` 代表临时试排，`snapshot=saved` 代表磁盘已保存版本。两者均返回 `saved=false`。界面中未保存的变化不可见。若预览期间工程发生变化，先重新定位，不把旧帧用于新版本验收。

```python
from lib import inspect_project, preview_project
snapshot = inspect_project(project, summary=True)
report = preview_project(project, [1100000, 4500000], ops=ops,
                         timeline=snapshot["timeline"],
                         expected_revision=snapshot["revision"])
```

Python 时间为整数微秒。可省略 ops 查看已保存的效果。仅凭看到试排 PNG 不能声称已修改草稿。

## 兼容性

已在剪映专业版 Windows 12.0.8.15040、本地草稿 199.0.0、Python 3.12 和 Pillow 11.3 上验证；macOS 已在剪映 12.0.0 官网版、草稿 197.0.0、Python 3.14 和 Pillow 13 上验证。依赖该版本安装目录内的 bun（Windows 为 bun.exe）、videoeditor_addon.node 和配套资源（Windows 在版本目录，macOS 在 .app/Contents/Frameworks），使用本机已有组件，不随包分发。可用 JIANYING_INSTALL 指定实际安装版本目录（macOS 指向 .app/Contents）。组件接口可能随升级变化，渲染失败或校验未通过会明确报错，不回退到原视频帧。没有 Pillow 时 PNG 由内置写入器生成。

当前输出为 SDR 合成静帧，适合 AI 判断排版与遮挡。实际导出的编码、色彩管理、HDR、依赖专有服务或外部缓存的效果可能不同。连续播放流畅度、声音、口型及真人打码全程覆盖需要单独验收。
