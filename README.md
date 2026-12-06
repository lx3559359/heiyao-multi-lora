# 黑曜Clip LoRa加载器

由黑曜资源提供。 [黑曜资源官网](https://openheiyao.top/)

## 使用

在 ComfyUI Manager 搜索 `heiyao-multi-lora`，安装后重启 ComfyUI。然后在画布添加「黑曜Clip LoRa加载器」。通过「新增 LoRA」和每行右侧的删除按钮按需调整槽位。勾选「带词」后，节点在场景词前插入该槽位选用的触发词。

- 「简短」为默认档，角色 LoRA 带入角色识别词和画风。
- 「头部」带入官网或本地预设的完整头部特征。缺少头部预设时，沿用该槽位生效的简短档，包括保存在工作流里的自定义词。正向提示词预览会列出发生回退的槽位。
- 「触发词」编辑当前档，可以仅保存到工作流，或保存为此 LoRA 的本机默认值。既有工作流里的自定义触发词保留在简短档。

将 `model` 输出接到采样器，将 `positive_prompt` 接到 `CLIPTextEncode` 的 `text` 输入。需要对 CLIP 应用 LoRA 时，把上游 CLIP 接入加载器，使用加载器的 `clip` 输出编码。节点类型 `PersonalLoRALoader` 支持既有工作流。

节点只在当前 ComfyUI 安装目录下的 `models/loras` 中选择、加载和核验权重，包括该目录里的子目录。分享工作流时，使用者需要把同版权重放到相同的相对位置。

在本机地址打开 ComfyUI 后，从「官网导入」可搜索角色名、风格名或粘贴官网 LoRA 详情链接。留空搜索会列出官网的已发布条目。作品、类型和底模筛选项来自官网标题，缺少标注的条目归到「未注明」或「其他 LoRA」。卡片可预览两档触发词。勾选卡片后可单独下载或批量下载并添加到新槽位。校验一致的本地权重会直接复用。新文件以 `黑曜LoRa/文件名.safetensors` 保存，同名异版文件带版本与校验后缀。

1.4.0 起，新 LoRA 从官网详情读取发布时登记的权重文件名、版本、字节数和 SHA-256。已发布的旧条目可继续使用兼容索引。两档触发词从所选版本的说明中读取。

点击槽位里的「新版」可查看本地版本和官网版本。同款新版通过权重登记核对后，可选择「只下载」或「下载并切换当前槽位」。新版使用独立目录保存。切换保留槽位参数、简短／头部档位和自定义触发词。仅查询版本时无需会员下载额度。

点击「官网比对」即可查看本地和官网条目数量，按已有同版、本地缺少或权重待核对筛选卡片。节点按内容校验同版权重，可识别同一个文件的改名副本。勾选缺少的卡片后，节点使用当前官网账号最多同时下载两项，完成后刷新本地列表。点击「停止后续下载」后，已开始的下载会处理完，队列暂停。节点直接下载官网登记的独立 `.safetensors` 权重，校验文件大小和 SHA-256 后可在槽位中选择。官网缺少匹配的独立文件时，节点会提示该版本暂无直连。

点击「同步官网最新 LoRA」重新读取官网目录，并切换到「最新且缺少」。最新版本按同作品、角色或风格的官网条目名称和版本号判断。可以继续按作品、类型和底模筛选，再勾选要下载的卡片。同步目录无需登录，也不消耗下载额度。

遇到网络中断时，可在失败卡片上点击「重试 / 续传」。已接收的片段存放在 ComfyUI 用户目录中，正常重试会复用同一官网授权。支持字节范围的官网响应会从原进度续传，提供完整响应时会重新接收。授权失效时，先核对官网额度，再勾选允许重新申请后重试。下载完成并通过大小和 SHA-256 校验后才会进入 LoRA 列表。

「官网导入」、槽位「新版」和「官网比对」会逐个显示权重下载进度及校验状态。

## SD 1.5 固定种子对比示例

将 [三组对比工作流](examples/sd15-lora-ab.json) 拖入已安装本节点的 ComfyUI。按下表放好模型并刷新模型列表。

| 用途 | 本地文件 | 来源 |
| --- | --- | --- |
| SD 1.5 底模 | `models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors` | [Comfy Org](https://huggingface.co/Comfy-Org/stable-diffusion-1.5/blob/main/v1-5-pruned-emaonly-fp16.safetensors) |
| 狗狗角色 | `models/loras/dog_20230627135046-000018.safetensors` | [作者原页](https://civitai.com/models/99586?modelVersionId=106575) · [同一权重文件](https://huggingface.co/ArrayCats/LoRA-1.5/resolve/main/D-%E8%99%9A%E6%8B%9F%E8%A7%92%E8%89%B2/%E5%8A%A8%E7%89%A9/dog_20230627135046-000018.safetensors) |
| 水彩风格 | `models/loras/fladdict-watercolor-sd-1-5.safetensors` | [Fladdict](https://huggingface.co/fladdict/watercolor/blob/main/fladdict-watercolor-sd-1-5.safetensors) |

运行一次会生成 A 底模、B 角色、C 角色叠加水彩三张图，保存到 ComfyUI 输出目录中的 `heiyao-lora-ab` 文件夹。三组使用相同的底模、种子 `274829741`、512 × 512 画布、场景、负向提示词和采样参数。B 启用角色 LoRA，强度为 `0.8`。C 在 B 的基础上启用水彩 LoRA，强度为 `0.65`，对应触发词随槽位启用。修改场景时，把相同的新场景词填入三组。

## 更新与数据

点击节点上的「更新触发词」，可按文件大小和 SHA-256 匹配本机权重与官网的同版条目，批量同步两档触发词。同步只读取官网资料，工作流和本机手动保存的自定义触发词继续优先生效。

自定义触发词和官网设备身份写在 ComfyUI 用户目录下的 `__personal_lora` 中，独立于节点包目录。旧版配置仍在原插件目录时，新版首次加载会迁移现有文件。已在用户目录保存的值优先。

首次升级时，旧头部预设会复制到 `head_presets.json`。旧版自动复制的简短词以内容识别，同名且与简短默认值完全一致的非空记录会恢复为回退。其他头部词以及明确留空的记录会保留。若需要让头部档使用一份相同但独立的文本，可在头部档重新保存。旧文件 `head_triggers.json` 可用于核对原始内容。

在 Manager 中对 `heiyao-multi-lora` 检查更新，安装所需版本后重启 ComfyUI。

## 发布

新 LoRA 在官网详情登记权重版本、文件名、字节数和 SHA-256，每个权重版本使用独立的官网资源 ID。节点随包携带 `data/heiyao_verified_weights.json`，用于识别缺少官网登记的旧资源及工作流。

需要在线分发的功能更新通过本地验证后，递增 `pyproject.toml` 的版本号并提交到 `main`。在 GitHub Actions 运行 `Publish to Comfy Registry` 发布相同版本。该工作流使用仓库的 `REGISTRY_ACCESS_TOKEN` Secret。Registry 版本激活后，在 Manager 检查更新、安装并重启验证。 [Comfy Registry 发布指南](https://docs.comfy.org/registry/publishing)
