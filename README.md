# jianying-draft-kit

**让本地 AI 助手直接读写剪映专业版草稿的 Agent Skill。** AI 改完的仍是原生工程，可以继续在剪映里手动编辑；它还能在后台渲染合成画面，自己看图检查排版。

*An Agent Skill that lets local AI agents (Claude Code, Codex, Gemini CLI, OpenCode …) read, edit and preview **JianYing Pro** drafts on Windows and macOS. Everything it writes stays native and editable in JianYing.*

![platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-2ea44f) ![python](https://img.shields.io/badge/python-3.10%2B-blue) ![skill](https://img.shields.io/badge/skill-Agent%20Skills-orange)

## 为什么做这个

用 AI 操作剪映，常见条路，各有短板：

- **剪映官方MPC**——过于弱智。
- **模拟点击界面**——慢，容易点错，还会抢走鼠标键盘。
- **AI 生成画面再导入**——字幕、花字、打码都烧进了视频，没法在剪映里单独改。

jianying-draft-kit 走第三条路：直接读写草稿文件里的原生对象（片段、文字、蒙版、关键帧……），再调用剪映自带的渲染组件在后台出图，让 AI 对照画面检查。全程不用打开剪映窗口，不需要 MCP 服务和 API 密钥。

## 能做什么

| 类别 | 内容 |
| --- | --- |
| 读懂工程 | 轨道与片段概览、按时刻/轨道/素材筛选、单个对象详情、素材引用反查、缺失文件检查 |
| 时间线 | 轨道增删排序、分割、复制、跨轨移动、对齐、克隆工程 |
| 画面 | 独立换料（保留剪点、关键帧和效果）、裁剪、画布背景、蒙版、可随时间移动的局部马赛克 |
| 文字字幕 | 原生文字、描边/阴影/背景/发光、SRT 导入导出、关键词高亮、花字 |
| 动画节奏 | 入场/出场/组合动画、转场、关键帧、成组变速与同步、节拍标记 |
| 调色声音 | 调节、滤镜强度、音量、淡化、音效 |
| 组织复用 | 组合、复合片段及其内嵌时间线、属性复制、贴纸 |
| 看画面 | 后台渲染多轨合成帧；改动可以先试排版，不写入草稿 |

底层共 120 多个接口，`python jianying.py api` 查全表。

## 它怎么做到的

- **直接读写草稿**：Windows 的 `draft_content.json` 和 macOS 的 `draft_info.json` 都能读能写，多时间线工程按时间线定位；加密草稿自动解密、回加密。
- **只写原生对象**：加进去的字幕、蒙版、马赛克、关键帧都是剪映能选中、能调、能删的对象。原生能力做不到时会明说，不拿贴图或预渲染片段冒充。
- **后台预览**：调用剪映安装目录里的渲染组件（`bun` + `videoeditor_addon.node`），无窗口、静音地渲染指定时刻的合成帧给 AI 看。
- **写入有保险**：批量操作先校验工程版本，被改过就拒绝套用旧方案；写入前自动备份，单文件原子替换，中途失败尝试回滚；可先 `--dry-run`。

## 环境要求

| | Windows | macOS |
| --- | --- | --- |
| 剪映 | 专业版 12.0.8.15040（已验证） | 专业版 12.0.0 官网版（已验证，Apple 芯片） |
| Python | 64 位 3.10 以上，推荐 3.12 | 3.10 以上 |
| 后台预览 | 自带 | 仅官网版 `VideoFusion-macOS.app`；App Store 版没有渲染组件 |
| 可选依赖 | `Pillow`（图片导入与预览）、`cryptography`（加解密提速） | 同左 |

其他剪映版本请先在工程副本上试用。仅针对中国大陆版剪映专业版，国际版 CapCut 未经验证。

## 安装

1. 点右上角 **Code → Download ZIP**，完整解压。
2. Windows 双击 `install.cmd`；macOS 双击 `install.command`（或在该目录运行 `bash install.command`）。
3. 重新打开 AI 客户端或新建对话。

安装器只针对当前用户，不联网、不改 PATH、不覆盖已有的同名目录。它把技能装到 `~/.agents/skills/jianying-draft-kit`（Agent Skills 的用户级目录，Codex、Gemini CLI、OpenCode 等从这里发现技能），并为 Claude Code 的 `~/.claude/skills/` 建立指向同一份内容的链接。

## 上手

直接对 AI 说（路径换成你的工程目录）：

> 请用 jianying-draft-kit 只读分析 "D:\剪映草稿\样片"。概括各轨道的作用，找出片头、字幕和包装的剪辑规律。挑两处有文字的画面做后台预览，检查有没有重叠。不要改动或导出。

也可以在命令行用：

```powershell
python -X utf8 jianying.py view "工程目录"                       # 概览
python -X utf8 jianying.py inspect "工程目录" --summary         # 结构、素材引用
python -X utf8 jianying.py preview "工程目录" --at 1.1 4.5 7.5  # 后台渲染三帧
python -X utf8 jianying.py ops "工程目录" --ops 批次.json --dry-run
```

macOS 把 `python` 换成 `python3`。安装后 `jianying.py` 在 `~/.agents/skills/jianying-draft-kit/` 下，用绝对路径调用。

## 使用须知

- **写入前**先在剪映里保存并返回首页，保持目标工程关闭；工程开着时只读。
- 备份默认在 `~/.jianying-draft-kit/backups`，按工程相对路径保存，不含源媒体。
- 默认只改草稿：不导出成片、不上传、不发起付费任务。
- 预览图可能包含原片画面，注意保管。少量抽帧适合检查排版，**不能证明动态打码全程有效**，动态效果请在剪映里复查。

## 已知限制

- 依赖未公开的草稿格式，剪映升级后可能需要适配；升级后请先用副本试。
- 定格、倒放、智能抠像、运动跟踪、在线素材库等要在剪映界面里完成。
- 后台预览输出 SDR 合成静帧，与最终导出的编码、HDR 和色彩管理可能有差异；声音需要试听。
- 字体、花字、特效、音乐需要你在本机剪映里先下载缓存，工具不会自动下载。

## 免责声明

非官方项目，与剪映、字节跳动没有关联。“剪映”等名称归其权利人所有。请只处理你有权使用的本地草稿。

## 许可证

[Apache License 2.0](LICENSE)

包内 `runtime/` 的二进制文件（剪映 6.8 组件与微软 VC++ 运行库）不在此许可证范围内，版权归其各自所有者。
