# 调用与数据格式

从 `run.ps1` 所在目录执行，PowerShell 中把整个路径和视频路径加引号。输出任务建议放在本次用户工作区的 `outputs` 中。`setup` 安装到 F 盘共享技能运行库，`doctor` 查看当前依赖与二进制位置。

其他电脑安装前，先设置 `$env:WHITEBOARD_RUNTIME = Join-Path $env:LOCALAPPDATA 'whiteboard-video-skill'`，让依赖、模型与渲染脚本使用同一运行库。可用 `WHITEBOARD_PYTHON` 指定 Python 可执行文件。环境变量只对当前 PowerShell 会话生效；在 Codex 中运行时也要让它的会话继承同一配置。不配置运行库时使用原本的 F 盘路径。

```powershell
& './run.ps1' doctor
& './run.ps1' init --video 'D:/素材/口播.mp4' --job 'F:/项目/outputs/这条视频'
& './run.ps1' transcribe --job 'F:/项目/outputs/这条视频' --model small --language zh
# 编辑 plan.json，填入章节与要点，核对删减及裁框
& './run.ps1' review --job 'F:/项目/outputs/这条视频'
# 用户实际确认后，把 VERSION 和确认原话替换成真实值
& './run.ps1' approve --job 'F:/项目/outputs/这条视频' --version 'VERSION' --statement '两份稿确认，导图放两处'
& './run.ps1' render --job 'F:/项目/outputs/这条视频'
& './run.ps1' qc --job 'F:/项目/outputs/这条视频'
& './run.ps1' status --job 'F:/项目/outputs/这条视频'
```

首轮下载语音模型可能较大。`small` 为 CPU 兼容起点，清晰中文也需要抽听。`--model large-v3 --device cuda --compute-type float16` 适用于已经配置兼容 GPU 的机器。模型缓存放在共享运行库的 `models` 目录。不要把仅转写空白、哼唱或合成测试音频的结果当作实际识别质量证明。

已有转写可用 `import-transcript --job PATH --file PATH` 导入。接受本技能格式、faster-whisper 的 `{segments:[...]}` 或 Paraformer 的 `{transcripts:[{sentences:[...]}]}`；faster-whisper 秒数、Paraformer 毫秒会归一化。单独的文本或 SRT 无词级切点时只能做整句删减，不能编造单词时间。

`plan.json` 初始没有 AI 要点，Codex 必须阅读真实转写后填写。核心字段如下。

```json
{
  "title": "视频主题",
  "map_position": "both",
  "visual_style": "handwritten",
  "settings": {"width": 720, "height": 1280, "fps": 25, "intro_seconds": 6, "outro_seconds": 8, "write_seconds": 2.4, "render_subtitles": false},
  "crop": {"x": 0.25, "y": 0, "w": 0.5, "h": 1},
  "cuts": [{"start": 2.5, "end": 3.2, "reason": "长停顿", "kind": "pause"}],
  "delete_ids": [{"ids": ["s00001.w0002"], "reason": "独立口水词"}],
  "gains": [{"start": 4, "end": 4.2, "db": -12, "reason": "句间吸气"}],
  "chapters": [{"id": "c1", "title": "第一章"}],
  "points": [{"id": "p1", "chapter_id": "c1", "title": "先确认目标", "detail": "先明确这条视频给谁看", "evidence_ids": ["s00001"], "anchor_id": "s00001"}]
}
```

时间均为归一化后的原片秒数，词编号从 1 开始，每句词编号独立。`delete_ids` 可使用句编号或词编号；脚本根据编号计算实际切点，并在词边界留保护区。`cuts` 表示精确人工或检测区间；`gains` 只支持降低音量并保持时长。`crop` 为旋转校正后画面中的 0–1 归一化矩形，预览与渲染共用该裁框。`map_position` 可为 `intro`、`outro`、`both`，首版默认草案 `both`，以用户确认值为准。

要点必须按时间递增、章节连续；一个章节不能隔着另一章再次出现。每条要点至少一条仍有保留内容的原句引用。引用和 anchor 支持句编号或词编号。anchor 在被剪区间时回退到同一条仍保留的引用中的第一处；整条引用被删除时拒绝送审。

原始转写保存在 `transcript.json`。`review` 将生成两份 Markdown、章节导图 PNG、讲者裁框预览和记录版本哈希的 `review.json`。修改文稿的实际内容必须同步修改计划再重建确认稿。不能只改 Markdown 就沿用旧批准。送审文件本身也纳入哈希。

`approve` 校验版本并记录确认原话。`render` 先验证批准和源视频指纹，再按保留区间创建标准化母版和缓存片段。片头只展示一级主题，片尾按确认的导图分组展示二级要点，每页使用 `outro_seconds`。章节白板每页最多四个要点，过长内容会要求缩短，避免静默裁字。普通字体可用 `WHITEBOARD_FONT` 指定字体文件。

新任务默认 `visual_style: handwritten`、720×1280 竖版，可改为 1080×1920，也支持两种横版。字体使用 `assets/fonts/Xiaolai-Regular.ttf` 小赖字体，许可保存在同目录 `OFL-Xiaolai.txt`。字体来源为作者仓库 https://github.com/lxgw/kose-font ，选择它来近似参考图的圆润手写字形；仅凭截图无法确定原图的字体名称。可用 `WHITEBOARD_HAND_FONT` 指定其他字体文件。字符通过字体中心线逐渐描绘，模拟手写视觉，标准笔顺不保证。框线和箭头按路径依次画出，不调用图像或视频生成 API。`write_seconds` 为每条要点的目标书写时长，临近下一点时自动缩短，避免写到一半被下一点覆盖。剪口两边共享同一份剪后时钟，动画不会重新从头开始。

每条要点可选 `frame: true` 画外框，默认采用自由文字。可选 `link_from: p1` 表示由同页前一个要点 p1 指向当前要点，只在口播支持这个步骤关系时填写，默认无连线。并排要点绘制横向箭头，竖排要点绘制纵向箭头。标题与说明尽量各一行，排版不下会要求改稿。

方框采用平顺圆弧连接的圆角矩形，描绘动画沿其连续轮廓行进。线条端点采用圆头，局部三倍采样后抗锯齿缩回目标分辨率。其他形状也优先采用平滑曲线。

竖版参考布局中，头像内径为画面宽度约 35%，中心位于画面高度约 80%；蓝色环外径约为画面宽度 37.5%，采用内侧白边和两层柔光。按截图视频内容区估算布局比例，画面中不包含手机状态栏或平台控件。白板允许范围为横向 4%–96%、纵向 7.8%–62.5%；字幕留白带为纵向 63.5%–69%。字体和图形超出白板范围时会要求调整计划。

按用户要求将 `settings.render_subtitles` 设为 `false`。留白区在所有白板动画帧中保持纯白，光晕也不会侵入。此技能默认将字幕区留白，由用户自行后期添加。

每条要点可通过 `layout` 细调版式，例如下面这条大号中心结论。`x`、`y`、`w` 和 `detail_y` 是画幅归一化比例，`font_size`、`detail_size` 是以 720 像素宽竖版为基准的字号。

```json
{"layout": {"x": 0.08, "y": 0.275, "w": 0.84, "font_size": 49, "detail_y": 0.335, "detail_size": 25}}
```

缺少 `visual_style` 的旧任务继续采用 `classic` 横版卡片。任务里的 `board-preview.png` 包含讲者、发光边框和实际白板版式，用于确认字体、位置和留白；实际书写进度由出点和每条要点的书写时长驱动。

渲染日志在任务 `work` 中。重跑复用完整且哈希匹配的片段。若任务锁被其他进程占用，等待该进程完成。退出后操作系统释放锁。源视频只读；全量母版会占用额外磁盘，已剪缓存也保留在任务内，方便恢复。

`qc` 输出自动检查报告、成片时间轴及抽帧。程序验证不包含人工语义审查或完整听审。没有真实素材时，说明仅合成测试通过。片头/片尾图增加静音时长，原口播内容的声音保持原声。

## 两级思维导图

默认样式为白底、蓝色圆角中心主题、平滑蓝色分支和深灰无衬线正文，横向向右展开。结构为中心主题、一级分支、二级要点。二级要点只能含文字与对应黄金要点编号，不能再包含子节点。

导图采用紧凑布局，中心框宽度按标题计算，二级分支随各自一级标题的实际宽度定位，横向连接约为两三个字宽。纵向间距按文本行数安排。中心框使用更大的圆角，分支转弯使用连续圆弧，端点圆润。独立示意图可使用 `draw_tree(..., tight=True)` 裁去外部多余留白，视频渲染保持完整画幅。

连线采用共享竖向主干。父节点水平接入主干，主干保持笔直连续，各子节点在相应高度通过四分之一圆弧转为水平支线。主干统一绘制一次，中心接入位置形成平直的 T 形连接。

Codex 优先将内容精简为约 3–5 个一级主题，每个 2–3 个二级要点，具体数量随内容调整。可把多个黄金要点合并成一条短句，或只选最关键的要点，在第二份稿中呈现供用户确认。显式提炼结构示例如下。

```json
{
  "mindmap": {
    "branches": [
      {"title": "口播清理", "leaves": [
        {"text": "删去口水词与重复话", "point_ids": ["p1", "p2"]},
        {"text": "缩短长停顿", "point_ids": ["p3"]}
      ]}
    ]
  }
}
```

没有显式 `mindmap` 的旧任务从章节和要点派生同样的两级结构。片头页面只显示一级主题，片尾页面显示二级要点。竖版为保持可读性，每个回顾页面通常最多三组主题、六条二级短句；分支多时完整分页。单组超过三条时续页呈现。分页不会删除已经确认的短句，页码仅在多页时显示。
