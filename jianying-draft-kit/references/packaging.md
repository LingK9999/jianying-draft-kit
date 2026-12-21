# 文字、资源与复合片段

所有时间为整数微秒，inspect 命令行筛选用秒。以下数组交给 `jianying.py ops 工程目录 --ops 批次.json`。样例中的中文 ID 用 inspect 返回的实际 ID 代替。可用 `as` 记名，后续用 `$名字` 引用。工程若仍在编辑，只查已保存的快照。

## 先理解参考工程

- `inspect 工程目录 --kind subtitle` 只列字幕。`--kind text` 同时列标题和字幕。用 `--kind compound` 查复合片段，按需 `--inside 外层片段ID --kind text --detail`。可重复传 `--inside` 向内查找。子层时间相对当前子时间线，parents 列出各级取材和落点，revision 仍属于顶层工程。
- `[{"fn":"list_assets","query":"纸"},{"fn":"list_groups"}]` 一次取当前层资源、关联片段和真实组合。可按 kind 选 font、sticker、text_effect、animation 或对应素材类别。查询类操作单独成批时只读。不要把见到的共用素材当作需要同步修改的依据。
- 工程里的素材和当前机器的可用缓存是两件事。查本地缓存用 `resources sticker --query 地点 --details`、`resources text_effect --query 撕边 --details`、`resources font --query Bold --details`、`resources bloom`。贴纸与花字优先用资源 ID，缺少名称的候选以 ID 标注。只筛选能识别类型的本地条目，缓存存在不保证兼容、授权或导出权益。无自动下载。字体可按实际文件名去后缀选择，重名时用 `set_text` 的 `font_path`。
- 先在副本试用候选资源。缺失时从剪映对应面板正常获取，或保留现有样式并报告缺项。不要用贴图代替剪映花字、蒙版、打码等功能。

## 原生包装与字幕

```json
[
  {"fn":"add_text","text":"本期看点","start":0,"duration":2500000,"size":12,"as":"title"},
  {"fn":"set_text_style","seg":"$title","bold":true,"align":"center","color":"#FFE45C","stroke":{"width":26,"color":"#101521"},"shadow":true,"background":{"color":"#273859","radius":20}},
  {"fn":"import_srt","path":"D:/素材/新一期.srt","style":{"size":8,"stroke":true},"as":"first"},
  {"fn":"highlight_text","seg":"$first","keyword":"重点","color":"#FFDB35","size":10}
]
```

最后一步仅在首条含有关键词时使用。字幕也可直接传 content 字符串。支持 UTF-8、带 BOM 的 UTF-16、换行和时间偏移 offset。默认创建一条字幕轨，一条轨内不接受重叠。template 引用已有单样式文字，保留花字和发光，位置由 x/y 单独设置。`get_srt` 在结果中返回文本，按需给 track，include_titles 默认为 false。逐字识别时码不自动重排。

- `set_text_style` 可传 bold、italic、underline、align（left/center/right）、letter、line、size、color、font。letter/line 用面板数值。描边 stroke、阴影 shadow、背景 background 均可传 true、false、色值或对象。颜色为 #RRGGBB，opacity 为 0–100。描边 width 为 0–100。阴影可给 distance、angle、blur。背景可给 style（1 或 2）、radius、width、height、x 和 y。偏移 50 表示居中。
- `highlight_text` 按字面关键词设置部分文字的 color、size、bold，occurrence 从 1 起，省略会修改每次命中。多样式换文案前先看范围。内部按 UTF-16 字符边界定位。
- `set_text_glow` 传 color、strength、radius，enabled 为 false 时关闭。`set_text_effect` 传 name，省略清除花字。有些花字自带颜色及轮廓，实际以播放器为准。

```json
[
  {"fn":"set_text_effect","seg":"标题片段ID","name":"7404023782316313890"},
  {"fn":"add_sticker","name":"7361707287905439011","start":0,"duration":2000000,"scale":0.6,"x":280,"y":-60,"as":"pin"},
  {"fn":"group_segments","segments":["标题片段ID","$pin"]}
]
```

`replace_sticker` 保留片段的时间和变换。用 `ungroup_segments` 指定任一成员解除普通组合。分割、删除、复制或封装前先解除组合。组合不会替你判断跨轨跟随关系，须明确指定要联动的成员。

## 属性、片段和节拍

```json
[
  {"fn":"set_crop","seg":"画面ID","left":0.1,"right":0.9},
  {"fn":"set_canvas_background","seg":"画面ID","blur":3},
  {"fn":"copy_attributes","seg":"画面ID","targets":["目标一ID","目标二ID"],"attributes":["canvas","crop","motion"]},
  {"fn":"set_beats","seg":"音乐ID","times":[1200000,2400000],"mode":"add"}
]
```

- `set_crop` 保留相对原片左上至右下的 0–1 矩形，省略恢复完整画幅。`align_clip` 用 horizontal（left/center/right）、vertical（top/center/bottom）和像素 margin 对齐静态规则画面。背景 color 接受 #RRGGBB 或 #RRGGBBAA，blur 选 1–4 档，两者都省略即清空。
- `copy_attributes` 只替换选中属性。可用 transform、opacity、motion、crop、canvas、mask、blend、animation、text_style、volume、fade。源缺少的同类属性会从目标清除。静态变换与关键帧冲突时拒绝。motion 包含空间变换、不透明度及这些属性的普通关键帧，按片段时长比例映射，覆盖目标对应关键帧。自定义图线和外部关键帧不支持。text_style 保留目标文字与时码，不跨文案套用多样式区间。
- `duplicate_segment` 传 seg、start 和可选 track。普通视频、图片、音频、标题、字幕、贴纸可用。媒体源复用，伴生属性分开，默认在原轨的空位放置。带转场或复合依赖时先处理关系。`split_segment` 也可切静态文字和贴纸，左右各保留完整内容，有逐字时码或动画时拒绝自动切分。
- `get_beats` 查看用户节拍。`set_beats` 的 times 默认是工程绝对时刻，time_base 可改 source。mode 为 replace、add、remove。保留人工命名标记和 AI 节拍。只提供手动点位管理。

## 复合片段

```json
[
  {"fn":"make_compound","segments":["画面ID","标题ID"],"name":"片头","as":"opening"},
  {"fn":"edit_compound","seg":"$opening","operations":[{"fn":"set_text","seg":"标题ID","text":"新一期"}]}
]
```

新建时至少含一个视频或图片，支持普通字幕、贴纸、音频和选区内转场。首个可用画面轨作为外层位置。选区跨出转场、覆盖未选片段、含外部依赖、已有子草稿或组合时拒绝。剪映重新保存可能更换子层 ID，之后先查 `get_compound` 或 `inspect --inside`。

`edit_compound` 支持可独立编辑的内嵌时间线，保持总时长、帧率与画布。共享、外链、不明结构需在剪映中处理。`expand_compound` 仅用于简单、未裁短、未变换且没有附加效果的外层，优先恢复原轨，不代替复杂工程的手工还原。高风险操作先在副本核对实际层级。

## 需由剪映生成文件的操作

本机剪映 12.0.8（Windows）/ 12.0.0（macOS）实测，定格和倒放要由剪映生成缓存。通过界面操作测试副本，禁止对打开的草稿直接写入。定格时定位播放头、选中视频、执行时间线工具栏的「定格」，核对新增照片段及后续时码。倒放时选中目标片段执行「倒放」，等待处理结束并回放。不要硬编码坐标。关闭工程后 `inspect --check-files` 核对 freeze、reverse、reverse_path 与文件状态。跨轨时码变化需另核对。不要仅修改 reverse 标志或用外部生成的画面冒充原生功能。
