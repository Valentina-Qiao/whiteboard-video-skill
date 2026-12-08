# 白板教程视频制作 skill

英文调用名：`whiteboard-video-skill`。

将长口播视频整理成白板教程：先确认口播删减稿、黄金要点与思维导图，再剪辑原视频，按讲解进度自动书写文字、方框和箭头。画面保留蓝色发光圆形讲者，字幕区域留白，方便后期自行添加。

这是由 Codex 调用的 skill，包含操作说明和本地媒体处理脚本；当前没有独立前端页面。内容理解、删减判断和要点提炼由 Codex 完成，语音转写及视频渲染在本机执行。

## 效果参考

下面是版式示意，头像为占位素材；实际成片使用原视频中的讲者。

<img src="assets/reference-board.png" alt="手写白板与蓝色发光圆形讲者示意" width="360">

思维导图最多展开到第二级：中心主题 → 一级分支 → 二级要点。采用圆角中心框、短连接线和共用竖向主干，各支线通过圆弧平滑转向，内容多时分页。

![两级思维导图示意](assets/reference-mindmap.png)

## 工作流程

1. 导入视频，提取音轨并生成带时间戳的原始转写。
2. Codex 提出删减计划：口水词、重复话、长停顿；可定位的吸气做局部降音量。
3. 提交 **A-可剪辑口播稿**：拟保留原话、原片时间、拟删清单。
4. 提交 **B-黄金要点与思维导图**：要点、对应原句、大纲、导图和版式预览。
5. 用户确认两份稿，并选择导图放片头、片尾或两处。
6. 按确认计划剪辑，合成圆形讲者和动态白板，导出视频及自动检查报告。

改稿或修改计划会使原确认失效，需要重新确认。口播采用原声剪辑，删减稿中的保留句必须来自原话；润色后的表达用于上屏短句，不会凭空改写原声。

## 安装与调用

目前的启动脚本面向 Windows PowerShell。准备可运行的 Python，建议 Python 3.11 或 3.12；首次安装依赖及语音模型需要联网。

把本仓库克隆到 Codex 的技能目录，文件结构应为 `skills/whiteboard-video-skill/SKILL.md`。使用自定义 Codex 数据目录时，请调整以下路径。

```powershell
git clone https://github.com/Valentina-Qiao/whiteboard-video-skill.git "$env:USERPROFILE/.codex/skills/whiteboard-video-skill"
```

打开新的 Codex 会话，附上视频或提供本机绝对路径，再输入：

```text
使用 $whiteboard-video-skill 处理这个视频。
先给我可剪辑口播稿、黄金要点及思维导图，等我确认后再剪辑。
字幕区留白，不添加字幕。
```

### 首次配置本地运行库

在同一个 PowerShell 会话中设置运行库和 Python，然后安装依赖。`WHITEBOARD_PYTHON` 的示例路径需替换成自己的实际路径。

```powershell
$env:WHITEBOARD_RUNTIME = Join-Path $env:LOCALAPPDATA 'whiteboard-video-skill'
$env:WHITEBOARD_PYTHON = 'C:/Python312/python.exe'
Set-Location "$env:USERPROFILE/.codex/skills/whiteboard-video-skill"
& './run.ps1' setup
& './run.ps1' doctor
```

以上环境变量只在当前会话生效。后续从 Codex 调用时，需让 Codex 会话继承相同的 `WHITEBOARD_RUNTIME`、`WHITEBOARD_PYTHON` 配置，或在每次调用 `run.ps1` 前设置它们。未配置 `WHITEBOARD_RUNTIME` 时，保留原作者机器的默认目录 `F:/Software part/codex/agent-runtime/whiteboard-video-skill`。

`doctor` 检查本机依赖及 FFmpeg 位置。首次 `transcribe` 会按所选模型下载语音模型；CPU 可先从 `small` 开始。GPU 需要自行准备兼容的 CUDA 环境。

完整命令、`plan.json` 格式和异常处理见 [调用与数据格式](references/operations.md)。不通过 Codex 执行时，需自行填写和审核 `plan.json`；脚本不会自动补全 AI 要点。

## 视觉规则

- 默认白底黑色手写字，文字、圆角框与箭头随讲解逐步画出。
- 竖版默认 720×1280，可配置为 1080×1920。
- 讲者圆框居中靠下，内径约为画幅宽度的 35%，中心约在画幅高度的 80%；蓝色发光边框配内侧白边。
- 白板书写范围为画幅高度约 7.8%–62.5%，字幕留白带为 63.5%–69%。
- 默认不烧录字幕；片头、片尾导图位置由用户确认。
- 字体用随包小赖字体近似参考图。手写动画采用字体中心线模拟，不保证标准汉字笔顺。

## 成本与适用范围

本地转写和渲染不产生语言模型 token 用量，但消耗本机算力、磁盘和时间；Codex 的内容分析仍占用其会话用量。本项目不额外接入付费图像、视频或语言模型 API。

首版适合单人、固定机位的口播。人物圆框采用确认后的固定裁框，没有自动人脸追踪或人物抠像。多人、走动、强背景音乐、含糊发音和专业术语需要额外人工复核。

当前已完成合成素材上的流程与渲染检查；尚未以用户真实长口播视频完成端到端质量验收。转写准确率、删减自然度、吸气处理和长片渲染耗时，需要用实际素材校准。自动检查报告不能代替完整听审。

## 目录

```text
SKILL.md                 Codex 操作说明与审稿约束
agents/openai.yaml       中文显示名及默认调用提示
run.ps1                  本地命令入口
scripts/                 转写、剪辑、白板和导图渲染
references/operations.md 数据格式与操作细节
assets/                  字体、字体许可和版式参考
```

小赖字体来源：[lxgw/kose-font](https://github.com/lxgw/kose-font)，字体许可见 [OFL-Xiaolai.txt](assets/fonts/OFL-Xiaolai.txt)。字体许可仅适用于对应字体文件；本仓库暂未为其他代码另行声明开源许可证。
