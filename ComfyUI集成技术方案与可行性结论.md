# ComfyUI 双向集成：技术方案与可行性结论

> **核实范围**（结论全部来自实际源码/规范，不凭印象）：
> - 本仓库：[translator.py](file:///workspace/comfy-prompt-translator-236fq1u6/translator.py)（1574 行）、[translator.html](file:///workspace/comfy-prompt-translator-236fq1u6/translator.html)（1374 行，与 [index.html](file:///workspace/comfy-prompt-translator-236fq1u6/index.html) 字节一致）、[README.md](file:///workspace/comfy-prompt-translator-236fq1u6/README.md)。
> - ComfyUI 官方仓库 master 快照，版本 `0.49.0`（`comfyui_version.py`）。
> - ComfyUI_frontend 官方仓库 main（`comfyui-frontend-package==1.62.3`）。
> - 三个候选反推节点源码：`pythongosssss/ComfyUI-WD14-Tagger`、`kijai/ComfyUI-Florence2`、`Kosinkadink/ComfyUI-VideoHelperSuite`。
> - 浏览器侧规范：MDN《Local network access》、Chrome Platform Status 该特性条目。

---

## 一、托管形态判断（先回答"网页到底能不能连上 ComfyUI"）

### 1.1 五个硬事实

1. **ComfyUI 默认只监听回环**：`--listen` 默认 `127.0.0.1`，`--port` 默认 `8188`（`comfy/cli_args.py:63-64`）。
2. **默认没有 CORS，而且会主动拒绝跨站**：未加 `--enable-cors-header` 时装的是 `create_origin_only_middleware()`（`server.py:284-287`），它做两件事：
   - `Sec-Fetch-Site: cross-site` → 直接 `403`；
   - `Host` 与 `Origin` 主机名不一致 → `403`（`server.py:205-241`）。
3. **只有显式加参数才放行跨域**：`--enable-cors-header [ORIGIN]`（默认 `*`，`cli_args.py:67`）会把中间件换成 `create_cors_middleware()`（`server.py:161-176`），此时上面第 2 条的 `origin_only` 中间件**不会**被装入（二者是 `if/else`，`server.py:284-287`）。
4. **端口不同即跨源**：`http://127.0.0.1:8000` 的页面请求 `http://127.0.0.1:8188` 属于跨源，CORS 一样生效。**本地托管并不能天然绕过 CORS**。
5. **GitHub Pages（HTTPS）直连 `http://127.0.0.1:8188`**：
   - 混合内容：回环地址属于"潜在可信来源"，规范层面不算混合内容；但 Chrome 140/141 起灰度、**Chrome 142 正式把"公网页 → 回环/内网"收进 `loopback-network` / `local-network` 权限**（Chrome 145 进一步拆成两个权限）。**授权后浏览器才放松混合内容拦截**，未授权则请求失败（MDN 明确："permissions are restricted to secure contexts. On non-secure contexts, all requests will fail"）。
   - 也就是说：Pages 直连不是被"混合内容"一票否决，而是被**权限弹窗 + CORS + 浏览器差异**三重条件同时把住。
   - `WebSocket` 也在该权限管辖范围内（MDN 明确列出 WebSockets），所以 `ws://127.0.0.1:8188/ws` 同样不能当作稳定通道。

### 1.2 形态能力矩阵

| 形态 | 想法→提示词 | 生成工作流 JSON 并导入 ComfyUI | 读硬件/已装模型 | 直连提交出图 | 上传图片/视频 | 反向识别 |
| --- | --- | --- | --- | --- | --- | --- |
| 双击 `translator.html`（`file://`） | ✅ 现状即可 | ✅ 纯前端可做 | ❌ | ❌（`Origin: null` + `Sec-Fetch-Site` 判定，基本必 403） | ⚠️ 可读本地文件，但传不出去 | ❌ |
| `translator.py` 托管 + 反向代理（推荐） | ✅ | ✅ | ✅ | ✅ 零 ComfyUI 启动参数 | ✅ | ✅ |
| `translator.py` 托管但**不代理** | ✅ | ✅ | ⚠️ 需 ComfyUI 加 `--enable-cors-header` | ⚠️ 同上 | ⚠️ 同上 | ⚠️ 同上 |
| GitHub Pages（HTTPS） | ✅ | ✅ | ⚠️ 仅当 ComfyUI 加 `--enable-cors-header` 且浏览器授权 `loopback-network` | ⚠️ 条件性，非承诺 | ⚠️ 同左 | ⚠️ 同左，另加节点依赖 |

### 1.3 结论

- **GitHub Pages 的最大边界**：静态页 + 纯前端能力全量可用（长想法翻译、工作流 JSON 生成/校验/复制、ComfyUI 里的 `Export (API)` 回填）。**"直连出图 / 反向识别"只能作为 best-effort**，需要用户同时满足：ComfyUI 挂 `--enable-cors-header`、浏览器弹出并授予本地网络权限、且该浏览器没有更严格的策略。这三点都不可控，**不能写进产品承诺**。
- **本地 `translator.py` 托管是唯一能"零 ComfyUI 参数、零浏览器授权、全功能"的形态**，前提是加一个**服务端反向代理**：页面只同源请求 `http://127.0.0.1:8000/comfy/*`，由 Python 转发到 `127.0.0.1:8188`。这一步同时消掉 CORS、混合内容、本地网络权限、WebSocket 四个问题。
- **建议的产品结构**：同一份 HTML，运行时探测 `/comfy/system_stats`：通 → 增强模式；不通 → 静态模式（隐藏连机功能并给出三条排查指引）。Pages 与本地双击共用静态模式，行为完全一致。

---

## 二、ComfyUI 接口事实（端点、字段、真实行为）

以下均来自 `server.py` 实际路由；带 `/api` 前缀的等价路由由 `server.py:1347-1354` 统一注册，**两种写法都可用**。

| 用途 | 方法/路径 | 关键字段与行为 |
| --- | --- | --- |
| 设备与显存 | `GET /system_stats` | `system.{os,ram_total,ram_free,comfyui_version,python_version,pytorch_version,argv}`；`devices[]` 每项 `{name,type,index,vram_total,vram_free,torch_vram_total,torch_vram_free}`，**单位字节**（`server.py:776-827`） |
| 全部节点定义 | `GET /object_info` | 每节点 `{input:{required,optional}, input_order, output, output_name, name, display_name, category, output_node, python_module}`（`server.py:845-913`） |
| 单节点定义 | `GET /object_info/{class}` | 同结构；**必填下拉框的第一项就是"本机已安装文件列表"**，例：`CheckpointLoaderSimple.ckpt_name` 来自 `folder_paths.get_filename_list("checkpoints")`（`nodes.py:621-628`） |
| 模型目录枚举 | `GET /models`、`GET /models/{folder}` | 前者返回文件夹类型名数组，后者返回该目录文件名数组（`server.py:411-423`） |
| 上传文件 | `POST /upload/image` | `multipart/form-data`，字段 `image`（文件）、`overwrite`、`type`（`input`/`temp`/`output`）、`subfolder`；成功返回 `{name, subfolder, type}`（`server.py:470-552`）。**服务端不校验是不是图片**，`.mp4` 用同样字段名上传即可 |
| 提交任务 | `POST /prompt` | 体 `{prompt: <API 格式工作流>, client_id?, extra_data?, prompt_id?}`；返回 `{prompt_id, number, node_errors}`；校验失败返回 `400` + `{error, node_errors}`（`server.py:1166-1248`） |
| 查询历史 | `GET /history/{prompt_id}` | `{prompt_id: {prompt, outputs, status:{status_str:"success"|"error", completed, messages}}}`（`execution.py:1450-1474`） |
| 队列状态 | `GET /queue` | `{queue_running: [...], queue_pending: [...]}`，每项是队列元组，含 `prompt_id`（`server.py:1158-1164`） |
| 删除排队任务 | `POST /queue` | `{delete:[prompt_id...]}` 或 `{clear:true}`（`server.py:1250-1262`） |
| 打断执行 | `POST /interrupt` | **会打断"当前正在跑的那个任务"，可能是用户自己的出图任务 → 我们的方案不使用它** |
| 取回图片 | `GET /view?filename=&subfolder=&type=` | `type` 默认 `output`（`server.py:601`） |
| 文本回传 | 节点 `PreviewAny` | `OUTPUT_NODE=True`，返回 `{ui:{text:(value,)}}` → 出现在 `history.outputs[node].text`（`comfy_extras/nodes_preview_any.py:9-40`）。**这是"让工作流把识别出的文字交还网页"的关键零件** |
| 进度 | 仅 `WS /ws` | `send_sync("progress", {value,max,prompt_id,node})`（`main.py:513`），另有 `executing`/`executed`/`execution_success`/`execution_error`。**无 WS 时拿不到步级进度**，只能轮询 `/queue` + `/history` 得粗粒度状态 |

### 2.1 API 格式 vs UI 导出格式（转换点）

**UI 导出格式**（前端 schema：`packages/graph-model/src/workflowSchema.ts`）：
`{last_node_id, last_link_id, nodes:[{id,type,pos,size,flags,order,mode,inputs,outputs,properties,widgets_values}], links:[[link_id,origin_id,origin_slot,target_id,target_slot,type]], groups, config, extra, version}`

**API 格式**：`{"<节点id>": {class_type, inputs:{...}, _meta:{title}}}`，连线写成 `[源节点id字符串, 输出槽位]`。

前端 `graphToPrompt()`（`src/utils/executionUtil.ts:60-209`）里可以读到的转换规则，也就是我们必须处理的坑：

1. **`widgets_values` 是按控件顺序的数组，不是命名参数**。必须用 `/object_info` 的 `input_order`（`required` 在前、`optional` 在后）逐位映射成输入名；错位会**静默写错参数**（后端只校验类型，不校验语义）。
2. **`seed` 后面还有一个前端专用控件 `control_after_generate`**（`nodes.py:1612` 的 `"control_after_generate": True`）。它在 API 格式里**不存在**，按位置转换时必须跳过，否则后面所有控件整体错位。
3. 只有"没有被连线覆盖"的控件才写值；被连线的输入写 `[id, slot]`。
4. **虚拟节点不进 API**：`Reroute`、`PrimitiveNode`、`Note`、`MarkdownNote`；`mode` 为 `2(NEVER)`/`4(BYPASS)` 的节点要跳过（旁路还需按类型把上下游直接接起来）。
5. **数组型控件值要包 `{__value__: [...]}`**，否则会被当成"节点连线"（前端代码里就是这样处理的）。
6. 后端校验只遍历**节点声明过的输入**：多余键被静默忽略，缺少必填会报 `required_input_missing`（`execution.py:1020-1037`）。
7. `LoadImage.image` 的值就是上传返回的 `name`（有子目录时是 `subfolder/name`）。

**关键好消息（直接决定"复制到 ComfyUI 能不能用"）**：当前前端**支持直接加载 API 格式 JSON**——`app.isApiJson()` 的判定是"顶层每个值都是带字符串 `class_type` 和对象 `inputs` 的对象"（`src/scripts/app.ts:2413-2428`），加载入口 `app.loadApiJson()`（`app.ts:2200, 2430-2440`）会自动布局并还原节点图。

> 因此：**我们只生成 API 格式，一份 JSON 同时满足「拖进 ComfyUI 画布」和「`POST /prompt` 提交」**，不必再手写 `pos/size/links` 的 UI 布局。这能省掉一半生成器复杂度，也是避免"UI 格式字段漏写导致打不开"的最好办法。
> 唯一代价：拖入后节点是自动摆放的（`api→graph` 重建），不如原生工作流美观；缺失节点会变成占位节点（前端会提示缺哪个包）。

### 2.2 最小可用工作流模板（API 格式，SDXL 示例）

```json
{
  "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}, "_meta": {"title": "模型"}},
  "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "POSITIVE_PLACEHOLDER", "clip": ["1", 1]}},
  "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "NEGATIVE_PLACEHOLDER", "clip": ["1", 1]}},
  "4": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
  "5": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0], "seed": 123456789, "steps": 25, "cfg": 7.0, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}},
  "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
  "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "cpt"}}
}
```

反推工作流（以 WD14 为例，靠 `PreviewAny` 把文字带回来）：

```json
{
  "1": {"class_type": "LoadImage", "inputs": {"image": "uploaded_name.png"}},
  "2": {"class_type": "WD14Tagger|pysssss", "inputs": {"image": ["1", 0], "model": "wd-v1-4-moat-tagger-v2", "threshold": 0.35, "character_threshold": 0.85, "replace_underscore": false, "trailing_comma": false}},
  "3": {"class_type": "PreviewAny", "inputs": {"source": ["2", 0]}}
}
```

---

## 三、反向识别的可行路径

### 3.1 先给结论：核心 ComfyUI **没有**图像→文本节点

对 v0.49.0 全仓 `comfy_extras/*.py` 与 `nodes.py` 做了两类扫描（`caption`/`interrogate`/`WD14`/`Florence` 关键词 + "吃 IMAGE、吐 STRING" 的类签名），命中只有三个，且**都要额外权重**：

| 节点 | 来源 | 机制 | 额外权重 |
| --- | --- | --- | --- |
| `TextGenerateV2`（"Generate Text"） | 核心 `comfy_extras/nodes_textgen.py:49-97` | `CLIPLoader` 载入的 VLM 文本编码器 + images/videos/audios → 文本 | 需要 VLM（如 `CLIPLoader` 的 `qwen_image`/`joyimage`/`flux3` 类型对应 Qwen-VL 系列） |
| `WeVisOneDetect` | 核心 `comfy_extras/nodes_wevisone.py:70-92` | 视觉检测/分割，附带 `text` 输出（原始回答） | 需要 WeVisOne-VL |
| `Ideogram46MagicPrompt` | 核心 `comfy_extras/nodes_ideogram4.py:97-120` | 参考图 → 编辑指令式 caption | 需要 Qwen3-VL-8B + 专用 LoRA |

`CLIPVisionEncode` 这类只产出"条件向量"，不产出文字，**不能当反推用**。

> 所以必须对用户说清楚一件事：**"不依赖本机已有的其他模型" ≠ "不新增模型"**。图像语义化一定要一份描述模型，"用 ComfyUI 自己的工作流"只是把这份模型装在 ComfyUI 里跑，而不是另起 Ollama。这个预期差要在 UI 上写明。

### 3.2 三条可选路径（按推荐度）

| 方案 | 节点 | 产出风格 | 权重成本 | 判断 |
| --- | --- | --- | --- | --- |
| **A. WD14 Tagger（首选）** | `WD14Tagger\|pysssss`（自定义节点，返回 `STRING`） | danbooru 标签，**最贴近 ComfyUI 提示词语法** | ONNX，首次使用自动下载（需联网） | 与现有"词典+标签"产品形态最搭，成本最低 |
| **B. Florence-2（质量档）** | `Florence2Run`，`task` 支持 `caption`/`detailed_caption`/`more_detailed_caption`/`prompt_gen_tags`/`prompt_gen_mixed_caption`，`RETURN_NAMES` 里直接有 `caption` | 自然语言 + 标签两种都能出 | 0.5–1.5GB，`DownloadAndLoadFlorence2Model` 会联网拉 | 出图质量更好，但更重、更慢 |
| **C. 核心 TextGenerateV2（免装节点）** | 核心自带 | 自然语言描述 | 需要 VLM 文本编码器 | 只在较新版本存在，且用户得有 VLM 权重；无权重时无解 |
| D. 云端 API 节点（不推荐） | `GeminiNodeV3` / `OpenAIChatNode` 等 | 自然语言 | 无本地权重，但要 key/额度 | **服务商侧有内容审核，与本产品"无审核层"原则冲突**，仅作可选开关 |

补充：Florence2/WD14 都是"节点存在但权重可能没装"的状态。WD14 会在首次调用时自行下载；Florence2 的 `DownloadAndLoadFlorence2Model` 也是。**必须在 UI 上明确提示"这一步会在 ComfyUI 里下载 N MB 权重，首次较慢"**，否则用户会以为卡死。

### 3.3 能力探测与降级链（不臆造节点的关键）

启动/首次打开上传区时：

1. `GET /object_info`（一次拿全，缓存到 `sessionStorage`，几 MB 量级，注意页面别每次刷新都拉）。
2. 计算 `capabilities = {wd14: !!obj["WD14Tagger|pysssss"], florence2: !!obj["Florence2Run"] && (!!obj["DownloadAndLoadFlorence2Model"] || !!obj["Florence2ModelLoader"]), textgen: !!obj["TextGenerateV2"], previewAny: !!obj["PreviewAny"]}`。
3. 按优先级选路：`wd14 → florence2 → textgen`；`previewAny` 缺失时无法回读文字（这是硬依赖，需在能力表里显示为"不支持"）。
4. **一个都没有**：上传区置灰，给出可操作指引（装哪个节点、装完刷新），并保留**零模型兜底**：浏览器本地 canvas 统计主色/明暗/画幅/饱和度 → 生成 3–5 个弱标签（"warm tone""high contrast""portrait orientation"）。这个兜底很弱，但能让功能区不至于完全空白，且**零依赖、零上传**。

异常分支要逐条定义：

| 情况 | 处理 |
| --- | --- |
| 节点缺失 | 不发请求，直接展示"缺 XX 节点"和安装指引 |
| 节点在、模型缺 | 允许提交，UI 标"首次将下载权重"，超时上调到 10 分钟 |
| 队列被占 | 只 `POST /queue {delete:[自己的 prompt_id]}`，**绝不 `/interrupt`**（会打断用户正在跑的出图） |
| 超时 | 保留 `prompt_id`，给"继续等待 / 取消（从队列删除）"两个按钮，不无限转圈 |
| 执行报错 | 解析 `history.status.messages` 与 `node_errors`，映射成中文原因（缺节点/缺模型/显存不足/输入非法/校验失败） |
| ComfyUI 未启动 | 探测 3 秒超时 → 静态模式 + 启动指引 |

### 3.4 视频抽帧：放浏览器，不放后端

**推荐：浏览器端抽帧**（零依赖，符合单文件约束）
- `<input type=file accept=video/*>` → `URL.createObjectURL` → `<video>` → 按 `seeked` 事件跳到 N 个等距时间点 → `canvas.drawImage` → `canvas.toBlob('image/jpeg', 0.85)` → 逐帧 `POST /upload/image`。
- 参数：4–8 帧；最长边缩到 768（够识别、上传小）；相邻帧用 8×8 灰度直方图做差异去重（避免全黑/静止重复帧）。
- 限制（要写进 UI 提示）：**只能解码浏览器支持的容器/编码**（mp4/h264、webm 基本可用；mkv、hevc 视浏览器而定），长视频 seek 会慢。

**备选：服务端抽帧**（不引入任何新依赖，但依赖 ComfyUI 版本）
- 本快照（0.49.0）核心已有 `LoadVideo`（`comfy_extras/nodes_video.py:353-372`，输入 `file` + `upload=video`）与 `GetVideoComponents`（同文件 `320-339`，输出 images/audio/fps…），且 `requirements.txt` 里有 `av>=17.1.0`，**即装即用，不需要 VHS**。
- 用法：整段视频用同一 `/upload/image` 上传（服务端不卡类型），工作流里 `LoadVideo → GetVideoComponents → VideoSlice/ImageFromBatch` 取帧，再进反推节点。好处是完全避开浏览器解码差异；坏处是**老版本 ComfyUI 没有这两个节点**，必须靠 `/object_info` 探测。
- 老版本兜底：`VHS_LoadVideo`（VideoHelperSuite），参数 `force_rate/frame_load_cap/skip_first_frames/select_every_nth`。

**不建议**：让 `translator.py` 调 `ffmpeg`——直接破坏"Python 仅标准库"的硬约束，且要求用户装外部程序。

**多帧融合**：tag 型（WD14）取并集 + 词频排序，保留出现 ≥2 帧的标签；描述型（Florence）取中间帧的 `more_detailed_caption`，其余帧只用作补充。

---

## 四、硬件自适应生成工作流的规则

### 4.1 读什么

1. `GET /system_stats` → `devices[0].vram_total / vram_free`（字节）、`system.ram_total/free`、`comfyui_version`（**用它判断能力边界，而不是猜**）。
2. `GET /object_info` → 各加载器的下拉列表 = **本机真实已装文件**：
   - `CheckpointLoaderSimple.ckpt_name`（`checkpoints`）
   - `UNETLoader.unet_name` + `weight_dtype`（`diffusion_models`，含 `fp8_e4m3fn` 等，可用于省显存）
   - `VAELoader.vae_name`、`CLIPLoader.clip_name/type`、`LoraLoader.lora_name`
   - `KSampler.sampler_name/scheduler`（**取值随版本变化**，必须读，不能硬编码）
3. 可选 `GET /models/{folder}` 统计各目录文件数，用于"你还没有 XL 模型"这类提示。

### 4.2 决策顺序

1. **定模型族**：按文件名关键词匹配（`sdxl`/`pony`/`illustrious`、`sd15`/`v1-5`、`flux`、`sd3`、`qwen`、`wan`…），并校验该族所需节点是否都在 `/object_info` 里（Flux 需要 `DualCLIPLoader`、`VAELoader`、`FluxGuidance`、`EmptySD3LatentImage`）。
2. **不允许凭空写文件名**：所有下拉值必须来自第 4.1 步取回的真实列表；识别不出族就**让用户在下拉里选**，选完再生成。
3. **按显存定档**（`vram_total`）：

| 档 | 显存 | SD1.5 | SDXL | Flux |
| --- | --- | --- | --- | --- |
| T0 | < 6GB | 512×512，20 步，cfg 7 | 768×768，20 步 | 不建议 |
| T1 | 6–8GB | 640–768，20–25 步 | 832×1216 或 1024²（看 `vram_free`），20–25 步 | 768²，UNET 用 fp8，schnell 4 步 |
| T2 | 8–12GB | 768² | 1024²，25 步 | 1024²，fp8 |
| T3 | 12–16GB | 768–896 | 1024²，25–30 步 | 1024²，fp8/fp16 |
| T4 | 16–24GB | — | 1152² | 1024–1280 |
| T5 | ≥ 24GB | — | 1536² | 1280–1536 |

4. **采样器/步数按族给模板**（只是默认值，允许用户在页面上改）：
   - SD1.5：`dpmpp_2m` + `karras`，20 步，cfg 7；
   - SDXL：`dpmpp_2m` + `karras`，25 步，cfg 7；
   - Flux：cfg **必须 1.0**，引导强度走 `FluxGuidance`（默认 3.5），dev 20–28 步 / schnell 4 步；
   - 若模型名含 `turbo`/`lightning`/`lcm` → 4–8 步，cfg 1–2。
5. **显存不足的处理顺序**（逐级下降，不要一次跳到底）：
   ① 分辨率降一档（仍为 8 的倍数，`EmptyLatentImage` 的 `step` 是 8）→ ② `batch_size=1` → ③ `UNETLoader.weight_dtype=fp8_e4m3fn` → ④ 换列表里更小的 checkpoint。
6. **提交前静态校验**（在页面里做，省一次 400）：`class_type` 全部存在于 `/object_info`；combo 值在选项列表内；连线两端节点存在；必填输入齐全；数值在 `min/max` 内。
7. **提交后兜底**：捕获 `history.status.status_str == "error"`，若 `messages` 含 OOM/显存关键词，**自动降档重试一次**（并在 UI 说明"已自动降档"）。其余错误不重试，直接展示映射后的原因。

---

## 五、目标架构与数据流

### 5.1 本地增强模式（推荐主路径）

```
浏览器  http://127.0.0.1:8000/
  translator.html（单文件，ES5）
        │  同源请求
        ▼
  translator.py  ── /comfy/* 反向代理 ──▶  ComfyUI  http://127.0.0.1:8188
        │                                   ├─ /system_stats
        └─ 现有 /api/translate、/api/dict     ├─ /object_info
           /api/config、/api/unload（不动）   ├─ /upload/image
                                             ├─ /prompt
                                             ├─ /history/{id}
                                             ├─ /queue
                                             └─ /view
```

代理实现要点（**只用标准库**）：
- 用 `urllib.request` 或 `http.client`，上游地址固定为配置项 `comfy_base`（默认 `http://127.0.0.1:8188`），**不接受页面传入的任意 URL**（防 SSRF）。
- **路径白名单**：`system_stats`、`object_info`（含子路径）、`models`（含子路径）、`upload/image`、`upload/mask`、`prompt`、`history`（含子路径）、`queue`、`view`、`interrupt`（仅内部用，可不开放）。
- **请求体原样转发**：上传是 `multipart/form-data`，直接透传 `body` 与 `Content-Type`，不解析 multipart（省掉一堆边界处理），只补 `Content-Length`。
- **响应原样回传**：保留状态码与 `Content-Type`；`/view` 是二进制，直接写 `wfile`。
- 只绑定 `127.0.0.1`（现状如此），默认不开公网。
- **不使用 WebSocket**：进度用 `/queue` + `/history` 轮询（1s 间隔，指数退避到 3s），完全避开 WS 的权限/代理复杂度。

### 5.2 静态模式（GitHub Pages / 双击）

- 页面资源全部内联，无外部依赖 → Pages 可直接托管。
- 连机能力：可选填 `COMFY_BASE`（默认 `http://127.0.0.1:8188`），直连；失败时展示三条排查指引（① 用 `--enable-cors-header` 启动 ② 浏览器允许本地网络访问 ③ 改用本地 `translator.py`）。
- 所有生成/校验/复制功能**不依赖连机**，硬件信息允许手动填（"我用 12GB 显卡，模型是 xxx"），照样能生成合法 JSON。

### 5.3 建议新增的接口约定（薄后端）

只需一个聚合接口，其余让页面直接走 `/comfy/*`：

```
GET /api/comfy/probe        → 200 {ok:true, version:"0.49.0", device:{name,vram_total,vram_free},
                                    nodes:{wd14:bool, florence2:bool, textgen:bool, previewAny:bool},
                                    models:{checkpoints:[...], diffusion_models:[...], vae:[...], text_encoders:[...]},
                                    samplers:[...], schedulers:[...]}
                            → 503 {ok:false, error:"..."}   （3 秒超时）
```

页面侧流程：`probe` → 决定模式 → 生成工作流（纯前端）→ `POST /comfy/upload/image` → `POST /comfy/prompt` → 轮询 `GET /comfy/history/{id}` → `GET /comfy/view?...` 显示图片 / 读 `outputs[node].text` 回填提示词。

---

## 六、文件级改动清单

| 文件 | 改动 | 说明/风险 |
| --- | --- | --- |
| `translator.py` | ① 配置新增 `comfy_base`（`config.json`，向后兼容）② 新增 `/comfy/*` 代理方法（约 60–80 行，`urllib`）③ 新增 `/api/comfy/probe` 聚合 ④ `--comfy` 命令行参数 | **不改**现有 `/api/translate`、`/api/dict`、`/api/config`、`/api/unload` 与 CLI 行为；仍只用标准库 |
| `translator.html` | 新增三个区块：图片/视频上传与反推、硬件信息、工作流预览/复制/提交；新增 ES5 内联模块（能力探测、工作流生成、提交轮询、抽帧） | 现有 `DICT`/`translate()`/`dynamicNegative()`/`selftest` 一律不动；新增代码保持 ES5 语法（`var`/`function`/`Promise` 可用，不用箭头/模板串/`let`） |
| `index.html` | 与 `translator.html` **字节级同步** | 这是已确立的工程约束（当前 md5 相同），改完必须重新校验 `md5sum` |
| `README.md` | 增加"两种运行形态"、"ComfyUI 需装节点"、"Pages 的限制"三节 | 现有"百度联想词典"描述已与代码脱节，可顺手改成 MyMemory，但属独立小修 |
| `dict_user.txt` / `config.json` | 新增键，不破坏旧键 | `config.json` 已在 `.gitignore`，只增加默认值读取 |
| 自测 | `translator.html#selftest` 增加 2 条用例（长想法整句、含未登录词） | 仓库无测试框架，只能沿用 `selftest` 人工比对 |

**不做的事**：不加 `requirements.txt`、不引第三方包、不建目录、不改监听地址、不新增内容审核逻辑。

## 七、分期顺序（先做哪个最小闭环）

| 期 | 内容 | 形态可用性 | 验收标准 |
| --- | --- | --- | --- |
| **P0（零代码）** | 现状：长想法→提示词；在 ComfyUI 里 `Workflow → Export (API)`（前端文案确认为 `Export (API)`）导出，手工替换 `text` 字段 | 全部形态 | 手工能跑通一次出图 |
| **P1（纯前端，Pages 可跑）** | 工作流生成器：读真实模型列表（连不上就手填）、按档位生成 API JSON、静态校验、一键复制 | Pages / 双击 / 本地 | 生成的 JSON 拖进 ComfyUI 能加载且能出图 |
| **P2（本地最小闭环）** | `translator.py` 加 `/comfy` 代理 + `probe`；页面同源提交、轮询、显示结果图 | 本地 | 页面里"输入想法 → 出图"一条龙，零 ComfyUI 启动参数 |
| **P3（图片反推）** | 能力探测 + WD14/Florence2/TextGenerateV2 三选一 + `PreviewAny` 回读 + 降级指引 | 本地；Pages 条件性 | 上传图片 → 回填英文提示词 → 可直接再出图 |
| **P4（视频）** | 浏览器抽帧 + 多帧融合；服务端抽帧作为可选分支 | 本地 | 上传 10s 视频 → 得到融合后的提示词 |
| **P5（打磨）** | 错误中文映射、超时/队列体验、参数模板、OOM 自动降档 | 本地 | 常见 5 类失败都有可读提示 |

**最小闭环建议做到 P2**：不需要任何反推模型，只靠"生成本机合法工作流 + 提交 + 显示结果"，就能验证整条链路（代理、校验、轮询、取图）是否可靠；P3 再叠反推。

## 八、不改代码就能在静态页跑通的部分

1. **长想法 → 提示词**：现有 `translator.html` 双击即可，纯前端词典引擎，无审核、无上传。
2. **工作流 JSON**：在 ComfyUI 界面 `Workflow → Export (API)` 导出，把页面复制的正向/负向提示词粘到对应 `CLIPTextEncode` 的 `text`。
3. **反向识别**：若 ComfyUI 里已装 WD14 / Florence2，直接在 ComfyUI 界面跑反推工作流，把输出文本粘回页面（页面可直接当"中文整理"用）。
4. **本机硬件信息**：浏览器直接打开 `http://127.0.0.1:8188/system_stats` 即可看到显存/版本，用于手工选档。

> 也就是说：**"翻译 + 手工串联"这个闭环今天就能用**，缺的只是"自动组装工作流 / 自动提交 / 自动回读"三层便利。

## 九、风险清单

| # | 风险 | 影响 | 对策 |
| --- | --- | --- | --- |
| 1 | ComfyUI 版本漂移（本方案基于 0.49.0 快照；老版本没有 `LoadVideo`、`TextGenerateV2`） | 生成的 JSON 校验失败 | 全部能力以 `/object_info` 探测为准；**禁止硬编码节点/取值**；版本号写进错误提示 |
| 2 | 浏览器本地网络权限仍在演进（Chrome 142 收紧、145 拆权限） | Pages 直连随时变化 | 只承诺本地代理模式；Pages 直连标注为实验性 |
| 3 | 反推必须新增权重（"不依赖已有模型" ≠ "不新增模型"） | 用户预期落差 | UI 明示下载体积与首次耗时 |
| 4 | 首次下载失败/离线环境 | 反推不可用 | 探测 + 明确报错 + 弱兜底（主色/画幅标签） |
| 5 | 队列被他人任务占用 | 久等或误伤 | 只删除自己的排队项，**不调用 `/interrupt`**；超时给"继续/取消" |
| 6 | 视频编码浏览器不支持 | 抽帧失败 | 提示改用 mp4/h264；或走服务端 `LoadVideo` 分支 |
| 7 | 单文件体积与 ES5 可维护性 | 后续改动成本 | 新逻辑分段注释；共用函数不复制；两文件 md5 校验纳入发布步骤 |
| 8 | 模型族误判 | 生成非法工作流 | 下拉值只取真实列表；识别不确定就让用户选 |
| 9 | 云端 API 节点自带内容审核 | 违背"无审核层" | 默认不接，只保留显式开关 |
| 10 | 代理被滥用（SSRF/路径穿越） | 本机安全 | 固定上游 + 路径白名单 + 只绑 `127.0.0.1` + 不转发任意 Host |
| 11 | `/upload/image` 默认上限 100MB（`--max-upload-size`） | 大视频上传失败 | 优先传帧；整段视频仅在服务端抽帧分支使用 |

## 十、需要用户拍板的取舍

1. **反推方案选哪个**：WD14（轻、标签风、最省事）/ Florence-2（自然语言、质量高但重）/ 核心 `TextGenerateV2`（免装节点但要 VLM 权重）/ 云端 API（免权重但含审核）。
2. **是否接受"首次使用在 ComfyUI 内下载 0.1–1.5GB 权重"**（WD14 ≈ 百 MB 级，Florence ≈ 0.5–1.5GB）。这决定 P3 能否成立。
3. **视频抽帧走哪条**：浏览器端（零依赖、编码受限）/ 服务端（新版核心 `LoadVideo` 或 VHS，编码全但依赖版本）。
4. **GitHub Pages 是否作为正式入口**：若作为正式入口，需要在 README 写明"必须用 `--enable-cors-header` 启动 ComfyUI，并在浏览器允许本地网络访问"，且不能承诺 Safari/Firefox 表现。
5. **是否允许 OOM 后自动降档重试**（会二次占用队列，但体验最好）。
6. **反向识别的结果如何回到产品主流程**：直接覆盖正向提示词输入框（简单），还是保留"原文/识别结果"双栏让用户挑（更稳）。

---

### 附：本次核实到的关键代码位置（便于开发对照）

| 事项 | 位置 |
| --- | --- |
| 默认监听/端口/CORS 开关 | `comfy/cli_args.py:63-67` |
| 跨站拦截与 Host/Origin 校验 | `server.py:205-241, 284-287` |
| CORS 中间件（含 OPTIONS 处理） | `server.py:161-176` |
| 上传语义与返回字段 | `server.py:470-552` |
| `/prompt` 校验与返回 | `server.py:1166-1248` |
| 历史条目结构 | `execution.py:1450-1474` |
| 多余输入被忽略 / 必填缺失报错 | `execution.py:1020-1037` |
| `KSampler` 输入与 `control_after_generate` | `nodes.py:1606-1621` |
| 加载器下拉即已装文件 | `nodes.py:621-628, 992-997, 1017-1031` |
| `PreviewAny` 文本回传 | `comfy_extras/nodes_preview_any.py:9-40` |
| 核心视频加载/拆帧 | `comfy_extras/nodes_video.py:320-372` |
| 核心 VLM 文本生成 | `comfy_extras/nodes_textgen.py:49-97` |
| API→图 加载（前端） | `src/scripts/app.ts:2200, 2413-2440` |
| UI→API 转换规则（前端） | `src/utils/executionUtil.ts:60-209` |
| UI 工作流字段 | `packages/graph-model/src/workflowSchema.ts:104-112, 322-340, 447-460` |
| 反推节点接口 | `wd14tagger.py:170-205`（`WD14Tagger\|pysssss`）、`ComfyUI-Florence2/nodes.py:309-348`（`Florence2Run`） |
