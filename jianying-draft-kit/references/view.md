# 工程查询

用 `view` 只读指定时间线已保存的快照。每批只解析一次，在内存建索引，调用结束即释放。无需预处理、启动剪映、读媒体文件或预先生成 JSON。打开的工程可查询，未保存修改不可见。

## 按问题直接选择

```powershell
# macOS 把 python 换成 python3，下同
python -X utf8 jianying.py view "工程目录"
python -X utf8 jianying.py view "工程目录" --start 0 --end 10 --kind text
python -X utf8 jianying.py view "工程目录" --seg "片段ID"
python -X utf8 jianying.py view "工程目录" --inside "复合片段ID" --at 1.1
'[{},{"at":1.1},{"kind":"subtitle","start":0,"end":10}]' | python -X utf8 jianying.py view "工程目录" --batch -
```

同一层可合并 1–16 个查询。用 `--batch -` 传 UTF-8 JSON 数组，或 `--batch 文件名` 读数组文件。也可直接调用 `from lib import translate_project` 后执行 `translate_project(project, [{}, {"at": 1.1}], timeline=timeline, revision=revision)`。CLI 与 Python 的查询都以秒计。

返回的 `views` 与查询顺序相同。保留外层 `timeline`、`inside`、`revision`，并用 `timelines` 列出工程里全部时间线的 `id`、`name`、`update_time`。需要检验原版本时将 `revision` 传给 `view`、`preview` 或 `ops` 的 `--if-revision`。未指定时间线时读取主时间线；多时间线工程的主时间线可能是刚新建的空时间线（`overview` 为 0 条轨道、0 个片段），这时看 `timelines` 选有内容的那条传 `--timeline`。旧版单时间线没有 ID，省略 `--timeline`。复合片段可逐层重复 `--inside`，时码相对当前层，检查最终画面时回到顶层使用 `preview`。

| 问题 | 查询 | 返回范围 |
| --- | --- | --- |
| 工程或子时间线有什么 | `{}` | `overview` 返回当前层的轨道、片段数、显式组数、共享主素材数、缺失引用数和重复最多的 5 种文字样式 |
| 哪些片段符合条件 | `{"at":1.1}`、`{"group":"组ID"}`、`{"style":"样式编号"}` | `clips` 的 `total` 为全部命中数，`items` 按开始时间排序。默认 20 条，`offset` 从 0 开始，`limit` 为 1–50 |
| 某段具体怎么设置 | `{"seg":"片段ID"}` | `focus` 单独查询，返回主素材 ID 及引用数、基础变换、前 8 段文字样式、前 12 个附属引用和关键帧属性摘要 |

## 继续定位

- `at` 与 `start`、`end` 二选一，时间范围左闭右开。`span` 用秒，`target_us`、`source_us` 用微秒，均为起止时间对。组合筛选可用 `track`、`kind`、`material`、`style`、`group`。`kind=text` 包含字幕，`kind=subtitle` 只查字幕。复合片段作为 `compound` 单列，`can_enter=false` 表示无法进入子时间线。
- 只把同层的 `group` 当作显式组。若组容器与片段上的成员信息矛盾，相关对象会带 `group_conflict`。这时先核对原始资料。时段命中包含静音、隐藏的对象，不能据此判断画面或声音。
- `uses` 是当前层同一主素材 ID 被引用的次数。用 `material` 追问会同时找到主素材和附属引用。ID 和文件路径分别判断，需要实际文件与使用关系时查 `inspect` 或 `list_assets`。
- `style` 用文字的字体、色彩、描边、花字等属性归类，忽略文案和字符范围。样式编号仅供查询，无法直接用于编辑。位置、动画和排版效果另查。列表与详情的文字上限分别为 64、256 个字符，`text_truncated=true` 时用 `inspect --seg ID --detail` 读全再改。
- 需要画面判断时直接使用 `preview` 查看合成图。修改走原有的原生操作，写入前核对占用和版本。翻译结果不写回草稿。
