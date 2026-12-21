# 参数与常见组合

适用于本地 Windows 和 macOS 剪映专业版。Windows 验证环境为 Python 3.12.10、剪映 12.0.8.15040、源样本版本 193.0.0（剪映保存测试副本后版本变为 199.0.0，升级后的副本已通过读取和批量修改测试）；macOS 验证环境为 Python 3.14、剪映 12.0.0 官网版（VideoFusion-macOS.app）、草稿协议 110.0.0（明文）和 197.0.0（加密），读取、批量修改、克隆和后台预览均已通过，并用剪映自带渲染组件回读了工具写出的加密草稿。其他版本先用副本。读取现有草稿使用随包的读写模块和兼容的本机剪映环境：Windows 草稿内容是 draft_content.json，macOS 12.x 是 draft_info.json（旁边同内容的 template-2.tmp 会一起更新），两者都能直接读写。视频和音频探测用 PATH 中的 ffprobe（没有时用剪映自带的），图片导入用 Pillow，单帧取证用 ffmpeg。无需运行独立 MCP 服务。可通过 JIANYING_INSTALL 指定剪映版本目录（macOS 指向 .app/Contents），通过 JIANYING_USER_DATA 指定剪映 User Data 目录。

## 批处理

每项用 `fn` 指定函数，省略 Python 签名的第一个参数 `d`。使用 `seg` 传第二个位置参数，其他参数直接写键名，或用 `args`、`kw`。用 `as` 命名带 ID 的结果，后续用 `$别名` 引用。分割返回两段，可用两个别名。批次内新增的轨道可能改变后续序号，优先用 ID。错误中的序号从 0 开始。

读取已有工程的概要及关联，路径和 ID 替换为本次实际值。

```powershell
# macOS 把 python 换成 python3，下同
python jianying.py inspect "工程目录" --summary
python jianying.py inspect "工程目录" --filename "镜头.mp4" --check-files
python jianying.py inspect "工程目录" --seg "片段ID" --detail
python jianying.py inspect "工程目录" --material "素材ID"
python jianying.py api --json
```

`usage` 是主素材引用，`related_usage` 是附属引用，`files` 按规范化路径合并多个素材 ID，`groups` 来自显式分组。缺少 ID 引用见 `missing_refs`。文件检查按需访问筛选结果，`inaccessible`、`unresolved` 和 `missing` 分别表示不可访问、无法解析和不存在。混排看每个片段的 `kind`。合成片段只列外层，内部独立时间线需要明确指定。时间区间左闭右开。主时间线优先读取索引的 main_timeline_id，缺省时按未删除项的更新时间选取。打开中的工程只能取得已保存快照。

以下各段为独立示例。使用真实 ID 替换占位符。每次执行前匹配对应工程的 `revision`。

### 只换一个引用，并改写原生标题

```json
[
  {"fn":"replace_media","seg":"要替换的片段ID","path":"D:/素材/新镜头.mp4"},
  {"fn":"set_text","seg":"标题片段ID","text":"本期标题"},
  {"fn":"set_target_range","seg":"标题片段ID","start":1200000,"duration":2400000}
]
```

默认复制主素材记录并重定向所选段，保留剪点、裁剪、缩放、关键帧和关联效果。原素材留在素材库。若要换同一素材 ID 的所有引用，才加 `all_refs:true`。同路径其他素材 ID 需另查。换料前检查源时长、画幅变化、倒放及分离原声。新画幅可能需要重新构图。

### 组合原生文字和动画

```json
[
  {"fn":"add_track","kind":"text","name":"章节","as":"titles"},
  {"fn":"add_text","track":"$titles","text":"第一章","start":0,"duration":2500000,"size":9,"color":"#FFECC0","y":-160,"as":"heading"},
  {"fn":"set_animation","seg":"$heading","panel":"text","kind":"in","name":"渐显","duration":400000},
  {"fn":"set_text","seg":"$heading","text":"新的开始"}
]
```

坐标为画布中心偏移像素，向右、向上为正。字体可显式传本机 `font_path`。原生字幕保留现有样式，逐字时码不会自动重算。多个样式改长度时须传 `style_ranges`，每段为 UTF-16 起止偏移。删除用 `delete_segment`，移到另一轨用 `move_to_track`，空轨才可 `remove_track`。视频组合动画用 `kind:"combo"`。转场 `set_transition` 传接缝前一段。

### 裁剪与同步

```json
[
  {"fn":"retime_group","segments":["画面ID","同期声ID"],"trim_in":400000,"speed":1.2,"followers":["下一镜ID","下一段同期声ID","下章标题ID"]},
  {"fn":"move_group","segments":["提示音ID","提示词ID"],"delta":-200000}
]
```

`retime_group` 用于起点与时长相同的正放恒速音视频。两端裁量为源微秒。只平移明确指定的 followers。单独调用 `set_speed` 或 `trim_source` 默认只联动同轨后续段，需自行控制 `ripple`。曲线变速、不同锚点、复合片段应单独计算。剪掉的范围会失去相应关键帧和标记。音频超出取材区间可能出现空尾，需要铺满时用 `loop:true`。

### 局部马赛克和声音

```json
[
  {"fn":"add_mosaic","start":200000,"duration":2500000,"width":340,"height":310,"strength":0.8,"positions":[[0,-270,10],[1250000,0,0],[2460000,250,0]],"as":"maskfx"},
  {"fn":"set_effect_mask","seg":"$maskfx","feather":0.03},
  {"fn":"get_effect_params","seg":"$maskfx"}
]
```

使用独立画面特效轨及其内嵌矩形或圆形蒙版。静态区域传 `x`、`y`。移动区域用 `positions` 指定段内微秒和中心偏移像素。调整强度用 `set_effect_params` 和 `params:{"effects_adjust_blur":0.8}`。蒙版形状用 `shape`。普通视频蒙版用 `set_mask`，用途为裁出画面。删除整个打码段用 `delete_segment`，单独清除特效蒙版会恢复全屏效果。仅适用于已缓存且有使用权限的资源。部分版本的特效蒙版带会员标记，导出权益需另核。主体自动跟踪、身份识别与无人值守隐私验收未实现。

`get_audio_params` 查询音量、静音、淡化和音效参数。对应写入用 `set_volume_db`、`set_fade`、`set_audio_effect_params`。已有调节片段用 `get_adjust` 和 `set_adjust`，后者传 `clip` 及 `start`。未传 clip 时会查找覆盖 start 的调节段，提供 duration 且没有覆盖段才新建。滤镜强度用 `set_filter_intensity`。参数查询和效果资源名可分别用 `api` 和 `resources`。资源查不到时，先让剪映在测试副本中正常缓存相应项目。

## 证据和回退

`python jianying.py frame "工程目录" --seg "片段ID" --at 1.25 --output "未占用的文件.png"` 只从本地正放源文件取一帧，合成效果使用 [preview 后台预览](preview.md)，输出放在工程外。时间是整条时间线的秒数，取帧受源帧率影响。此图不含合成、蒙版、花字或转场，不能用于证明打码成功。

`ops` 自动校验并在写前备份本次要改的文件，默认在用户主目录的 `.jianying-draft-kit/backups`。可传 `--backup-dir` 或配置 JY_BACKUP_DIR。备份按工程相对路径保存，不含源媒体。单文件原子替换，跨文件失败会尝试回滚。若期间发生占用或外部修改，保留现场和备份，重新核对文件，严禁直接覆盖新编辑。纯查询及 `--dry-run` 不备份、不落盘。中断后先查最新状态和已生成的对象，避免重复执行。

## Python 接口

将 Skill 根目录放在 Python 导入路径首位。库返回可序列化结果，命令行和未来 MCP 适配层都可以调用同一入口。

```python
from lib import inspect_project, execute
snapshot = inspect_project(project, summary=True)
result = execute(project, ops, timeline=snapshot["timeline"],
                 expected_revision=snapshot["revision"])
```

`inspect_project` 的时间参数使用微秒。需要内存操作时可用 `Draft`、`lib.native`、`lib.jy_ops`、`lib.jy_effects`。优先用 execute 批量提交，失败时舍弃该批内存状态。底层函数直接修改传入字典。
