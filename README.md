# ComfyUI 提示词离线翻译器

输入中文想法，不做任何审核或内容过滤，直接翻译为 ComfyUI 英文提示词，分别输出正向提示词（positive）与负向提示词（negative）。

## 软件形态
- **单文件网页版（推荐，`translator.html`）**：双击用浏览器打开即用，无需安装任何东西；翻译引擎全部在浏览器内运行，文本不上传服务器（见下方「网络补翻」说明）。
- **本地网页服务版（`translator.py`）**：Python 标准库实现，零第三方依赖；双击 `start.bat` 启动本地服务并自动打开浏览器。
- **命令行版（`translator.py --text`）**：适合批量/脚本调用。
- **小说 → 分镜面板（网页内）**：把小说文本交给本机 Ollama 拆成分镜镜头，导出 CSV / Markdown、每个镜头的 WAN 2.1 文生视频 API 工作流 JSON，或全部镜头的 ZIP；结果会明确标注来自模型还是规则降级。网页只产出文件，**不直接执行视频生成**（见下方「小说 → 分镜 → 视频工作流」）。

## 离线翻译实现方式
- **规则/词典引擎**：内置 **1065 条** ComfyUI 领域中英词典（画质摄影、风格、人物、发型发色、五官表情、服装、动作、场景、光影、物体、颜色等），按最长匹配分词；词典未收录的词**原样保留**并单独列出提示（可随时补进自定义词典）。
- **自定义词典**：`dict_user.txt`（网页版在页面内编辑并保存在浏览器里），一行一条 `中文 = 英文`（`#` 开头为注释），优先级高于内置词典。
- **网络补翻（仅单文件网页版，可选）**：勾选「未命中词用网络词典补翻」后，只有词典里没有的词会发送给百度联想词典接口查询英文释义，其余文本一律不上传；网络不可用时自动保留原词，不影响使用。联想词典为联想式释义，个别词可能不准，可用自定义词典覆盖。
- **可选本地大模型增强（仅 `translator.py` 版）**：本机装有 Ollama 时加 `--llm`，默认模型 `qwen2.5:7b`（可在 `config.json` 的 `ollama_model` 修改），Ollama 不可用时自动回退规则引擎。**按需加载、用完即卸**：每次翻译结束后立即卸载模型（`keep_alive=0`），平时不占显存；`py translator.py --unload` 可手动卸载。单文件网页版不含任何模型，不占显存。
- **无审核、无过滤**：代码中不存在任何内容审核或过滤逻辑，输入什么就翻译什么。

## 依赖安装
- **单文件网页版**：无依赖，任何现代浏览器直接打开 `translator.html` 即可。
- **Python 版**：只需 Python 3.8+，全部为标准库，无需 pip 安装任何第三方包。若 `python` 命令报 9009（被 Windows 应用商店占位程序占用），改用 `py` 命令（`start.bat` 已自动回退）。

## 使用说明
- 网页版：双击 `translator.html`；或双击 `start.bat`（`py translator.py --port 8000`，默认端口 8000）。
- 命令行版：
  - `py translator.py --text "一个女孩，长发"` 直接输出正/负向提示词
  - `--llm` 改用本地大模型翻译；`--negative "..."` 自定义负面提示词
  - `py translator.py --unload` 立即卸载本地模型，释放显存/内存
- 网页上可一键复制结果；「自定义词典」与「负面提示词模板」编辑后保存即时生效。

## 小说 → 分镜 → 视频工作流
把一段小说文本拆成分镜镜头，并导出可直接在 ComfyUI 里跑的 WAN 2.1 文生视频工作流文件。

### 使用方法
1. 先启动本机 Ollama（`ollama serve`，并已 `ollama pull qwen2.5:7b`），再启动本服务：`py translator.py --port 8000`。
2. 打开网页，切到「小说 → 分镜」面板，粘贴整章/整本即可：页面会自动按章节标题或长度切块（每块 ≤3000 字）并逐块生成。直接双击 `translator.html` 且无后端时自动走规则切分，启动 `translator.py` 后才会优先调用 Ollama。
3. 每个镜头都会明确标注来源：`ollama` 表示真实由本机大模型生成；`rule` 表示 Ollama 不可用／超时／返回内容无法解析，此时由前端按规则切分并写明原因，后端不会伪造模型结果。
4. 结果可导出 **CSV** 与 **Markdown**；也可为单个镜头导出 WAN 2.1 的 API 格式工作流 JSON，或一次性导出全部镜头的 **ZIP**。
5. 网页只生成提示词与工作流文件，**不直接执行视频生成**；把导出的 JSON 提交给你自己的 ComfyUI 队列执行。

### 后端接口
- `POST /api/storyboard`：请求 `{"text":"<单块小说文本，≤3000 字>","model":"<可选覆盖，空则用配置>"}`。
  成功返回 HTTP 200 `{"ok":true,"source":"ollama","model":"qwen2.5:7b","shots":[{"scene":"","characters":"","action":"","shot":"","duration":3,"zh_prompt":"","en_positive":"","en_negative":""}]}`；
  失败（Ollama 不可用、超时、返回非 JSON 或无有效镜头）返回 HTTP 502 `{"ok":false,"source":"rule","model":"...","error":"可读的中文原因"}`；
  `text` 为空返回 HTTP 400 `{"ok":false,"error":"text 为空"}`。
- `GET /api/config`：在原响应基础上增加 `ollama_model`（默认 `qwen2.5:7b`），`negative_template` 保持不变；`POST /api/config` 行为不变。
- 连续生成多块时模型按 `keep_alive`（默认 `10m`）驻留，避免每块重载；全部生成结束后前端会自动调用 `POST /api/unload` 释放显存，也可手动 `py translator.py --unload`。

### 视频模型准备（WAN 2.1）
按下面清单下载并放到 ComfyUI 对应目录，文件名保持不变：

| 文件 | 放置路径 |
| --- | --- |
| `wan2.1_t2v_1.3B_fp16.safetensors` | `ComfyUI/models/diffusion_models/` |
| `umt5_xxl_fp8_e4m3fn_scaled.safetensors` | `ComfyUI/models/text_encoders/` |
| `wan_2.1_vae.safetensors` | `ComfyUI/models/vae/` |

下载地址（Comfy-Org 官方 repackaged 仓库）：
- https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/blob/main/split_files/diffusion_models/wan2.1_t2v_1.3B_fp16.safetensors
- https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/blob/main/split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors
- https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/blob/main/split_files/vae/wan_2.1_vae.safetensors

显存参考：**8G 显存**建议 **480p、2–4 秒、batch 1**；仍然吃紧时用 `--lowvram` 启动 ComfyUI。分辨率、时长、batch 都写在导出的工作流 JSON 里，可直接改。

### 可选配置
`config.json`（与 `translator.py` 同目录，已被 `.gitignore` 忽略，不存在时全部用默认值）：

```json
{
  "ollama_model": "qwen2.5:7b",
  "ollama_story_keep_alive": "10m"
}
```

`ollama_model` 同时是翻译与分镜的默认模型；`ollama_story_keep_alive` 只影响分镜（连续多块生成时不重载模型，前端结束后调 `/api/unload` 释放）。

## 文件清单
| 文件 | 说明 |
| --- | --- |
| `translator.html` | 单文件网页版（双击即用，含网络补翻开关） |
| `translator.py` | 主程序（网页服务 + CLI 二合一，可选 Ollama 增强；含 `/api/storyboard` 分镜接口） |
| `start.bat` | Windows 一键启动脚本 |
| `dict_user.txt` | 自定义词典模板（Python 版读取） |
| `config.json` | 可选本地配置（`negative_template`、`ollama_model`、`ollama_story_keep_alive`），被 git 忽略 |

## 常见问题
- **翻译结果里有中文**：该词不在词典中，请加入自定义词典（页面内编辑或 `dict_user.txt`）。
- **网页版网络补翻不生效**：检查网络；百度联想词典接口需能访问 `fanyi.baidu.com`。
- **Python 版提示 9009**：用 `py` 替代 `python`。
