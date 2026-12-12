# 黑曜Clip LoRa加载器

在 ComfyUI 里用一个节点叠加加速、角色和画风 LoRA。每个槽位能独立调节权重、选择是否带入触发词。展开 **正向提示词预览**，就能核对送给文本编码器的内容。

[黑曜官网图文手册](https://openheiyao.top/heiyao-multi-lora.html) · [Comfy Registry](https://registry.comfy.org/nodes/heiyao-multi-lora) · [黑曜 LoRA 资源库](https://openheiyao.top/?kind=lora#lora) · [示例工作流](examples/sd15-lora-ab.json)

![黑曜多 LoRA 槽位特写，三行都已启用，只有第二行勾选带词，预览中角色词排在场景词前](.github/readme/slots.png)

图中三个 LoRA 都参与加载，**只有第二行勾选了「带词」**。预览第一段是南宫婉的触发词，第二段是你写的庭院场景。

[安装与接线](#安装与接线) · [本地槽位](#本地槽位) · [触发词](#触发词) · [查找与下载](#查找与下载) · [更新与管理](#更新与管理) · [常见问题](#常见问题)

## 安装与接线

1. 打开 ComfyUI 的 **Manager → Custom Nodes Manager**，搜索 `heiyao-multi-lora`，点击 **Install**。
2. 重启 ComfyUI 后端，刷新浏览器。双击画布空白处，搜索 **黑曜Clip LoRa加载器**。已有工作流里的节点类型为 `PersonalLoRALoader`。
3. 把本地权重放进当前 ComfyUI 的 `models/loras/` 或其子目录，刷新后在槽位里选择。还没有权重时，可以先看 [查找与下载](#查找与下载)。

> 截图采用 **1.7.1** 界面。截至 2026 年 12 月 13 日，[Comfy Registry](https://api.comfy.org/nodes/heiyao-multi-lora/versions) 将 1.6.1 标为 Active，1.7.1 标为 Flagged。以 Manager 提供的版本为准。1.6.1 支持下文的接线、槽位和两档带词，Civitai 搜索部分对应 1.7.1。

### 把节点接到现有工作流

打开一条已经能出图的工作流。先接模型，再接正向文字。下图用 Krea 2 演示，点击任意截图可查看大图。

![Krea 2 接线全图，左侧 UNET 接入黑曜节点，右侧 model 接采样器，positive_prompt 接正向 CLIP 文本编码器](.github/readme/wiring.webp)

| 从这里拉线 | 接到这里 |
| --- | --- |
| 底模或 UNET 加载器的 `MODEL` | 黑曜节点左侧的 `model` |
| 黑曜节点右侧的 `model` | K 采样器的 `model` |
| 黑曜节点右侧的 `positive_prompt` | 正向 CLIP 文本编码器（`CLIPTextEncode`）的 `text` |
| 正向文本编码器的条件输出 | K 采样器的 `positive` |

**CLIP 怎么接？** 图中的 CLIP 加载器直连文本编码器。需要把 LoRA 同时应用到 CLIP 时，将上游 CLIP 接到黑曜节点左侧的 `clip`，再从右侧的 `clip` 接到文本编码器。此时同一行的权重同时作用于模型和 CLIP。原工作流的负向条件、Latent、VAE 和保存节点沿用原有设置。

**找不到 `text` 接口？** 把 `positive_prompt` 的线拖到编码器文本框附近，出现连接提示后松开。旧版界面可右键文本框，选择 **Convert Widget to Input（转换为输入）**，再选 `text`。

## 本地槽位

点击 **＋ 新增 LoRA**，从下拉框选与底模匹配的权重。页首的 Krea 2 示例用了三个槽位。

| 槽位 | LoRA | 权重 | 启用 | 带词 |
| --- | --- | ---: | :---: | :---: |
| 1 | Krea 2 四步加速 | 1 | 开 | 关 |
| 2 | 南宫婉 | 1 | 开 | 开，简短档 |
| 3 | 黑曜动漫二次元 | 0.4 | 开 | 关 |

- **想减弱画风**，只调第 3 行的权重。想看去掉画风的效果，取消这一行的「启用」。停用或权重为 0 时，该行的触发词也会跳过。
- **想自己写角色词**，保留第 2 行的「启用」，只关「带词」。两项可以分开控制。
- **想删掉一行**，点该行最右侧的 **×**。临时对比时直接开关「启用」，可以保留原来的参数。

把原来正向文本框里的场景描述移到 `scene_prompt`，也可以先复制这句试试。

```text
standing under a wisteria pergola in a quiet ancient courtyard, full-body composition, soft morning light
```

这些权重数值只对应图中示例。换用其他 LoRA 时先参考作者建议，固定种子和采样参数，每次只调一项。

## 触发词

### 从简短档切换到头部档

打开 **正向提示词预览**，把第 2 行的「简短」改成「头部」。对照页首的预览，第一段多了发髻、银饰和眉间印记的描述，第二段庭院场景保持原样。

![南宫婉切到头部档，预览里新增发型、头饰和五官特征，场景词仍在最后](.github/readme/prompt-preview.webp)

- **简短** 是默认档，通常包含角色识别词和画风。画风 LoRA 使用作者提供的实际触发词。
- **头部** 在角色词基础上补充脸型、五官、发型、发色和头饰。没找到头部词时，节点沿用这一行生效的简短词，并在预览里标出槽位编号。
- 服装、动作、环境和光线写在 `scene_prompt`。场景由上游节点输入时，运行后可在预览中核对完整文字。

### 修改触发词并选择保存范围

先选档位，再点该行的 **触发词**。可以手动修改，也可以点 **导入 TXT** 读取黑曜说明里的「简短触发词」或「完整头部特征触发词」。

![头部特征触发词编辑器，底部可导入 TXT、仅保存到工作流、恢复本档默认值或保存为 LoRA 默认](.github/readme/prompt-editor.webp)

| 想怎样使用 | 选择 |
| --- | --- |
| 这次改词只跟着当前工作流走 | **仅保存到工作流** |
| 本机以后选到这份 LoRA 的同一档时也使用它 | **保存为 LoRA 默认** |
| 去掉当前工作流对这一档的修改 | **恢复本档默认值** |

工作流保存的自定义词优先。打开旧工作流时，原有自定义词保留在简短档。

## 查找与下载

从本机地址打开 ComfyUI，例如 `http://127.0.0.1:8188`。端口以你的启动日志为准。点击节点右上角的 **找 LoRA**，选择来源。

### 黑曜官网

打开 **找 LoRA → 官网导入**。留空搜索框，把作品、类型和底模都选为「全部」，取消「只看收藏作品」，点 **搜索** 即可浏览整个目录。筛选信息来自官网标题，找不到目标时也可以检查「未注明」或「其他 LoRA」。

![官网导入窗口，顶部可按作品、类型和底模筛选，下方为可勾选的 LoRA 封面卡片](.github/readme/official-catalog.webp)

**以南宫婉为例**，在搜索框输入角色名，也可以粘贴黑曜官网的 LoRA 详情链接。点卡片上的 **预览触发词**，核对底模、版本和两档内容，再勾选卡片。

![搜索南宫婉后勾选一张卡片，下方展示简短触发词和下载选项](.github/readme/official-search.webp)

- **下载所选** 将权重存到本地，保留当前槽位。
- **下载并导入所选** 会为每个选中的 LoRA 新增一个槽位。左下角可以指定「导入简短档」或「导入头部档」。
- 已有校验一致的权重会直接复用。新文件默认保存在 `models/loras/黑曜LoRa/`，同名异版会分开保存。下载前可登录官网账号查看额度。

### Civitai LoRA

使用 **1.7.1** 界面时，先点要放入权重的槽位，再打开 **找 LoRA → Civitai 搜索**。下图以 `watercolor` 为例。可同时填写底模，或勾选 **只看免登录可下载**，筛选已确认可匿名下载的版本。

![Civitai 搜索 watercolor，顶部提供底模和免登录下载筛选，点击封面进入版本页](.github/readme/civitai-search.webp)

点封面查看版本、示例图、触发词和下载权限。**先核对版本的底模，再选目标槽位。** 截图里的水彩版本适用于 ZImageTurbo，演示时只查看详情。实际使用时请切到匹配的工作流。

![水彩 LoRA 版本页，顶部是版本和权限，中间是示例图，下方是触发词及下载目标槽位](.github/readme/civitai-version.webp)

空槽位点 **下载并加入槽位**。已有权重的槽位会显示 **下载并切换槽位**。校验通过后，文件保存在 `models/loras/Civitai/` 下。作者提供的触发词可在对应槽位查看。

<details>
<summary>需要 API Key 的版本怎样授权？</summary>

1. 登录 [Civitai 账户安全设置](https://civitai.com/user/account/security)，进入 **Security & Apps → API Keys**，点击 **Add API key**。
2. 给密钥取名。如果页面提供权限预设，选择 **Read Only**。创建后复制完整密钥。
3. 展开 **Civitai 下载授权**，输入密钥并点 **使用密钥**，再返回版本页。界面输入的密钥只在当前后端会话生效。也可以在启动 ComfyUI 前设置环境变量 `CIVITAI_TOKEN`。

浏览公开目录无需登录。下载权限取决于你的 Civitai 账号和所选版本。

</details>

## 更新与管理

### 只更新当前槽位

点槽位右侧的 **新版**，对照本地文件和官网版本。图中两个版本相同，因此切换按钮为灰色。

![检查官网新版窗口，本地和官网均为南宫婉 v001，提示已是官网版本](.github/readme/version-check.webp)

有新版时，选 **只下载** 可保留现有工作流，选 **下载并切换当前槽位** 可直接使用新版。如果新版已在本机，点 **切换当前槽位** 即可。新旧文件分开保存，切换时保留权重数值、带词开关、档位和自定义词。

### 批量比对与同步

| 打开「更多」 | 可以做什么 |
| --- | --- |
| **官网比对** | 按文件内容区分「本地已有同版」「本地缺少」和「权重待核对」。改过文件名的同版权重也能识别。 |
| **官网比对 → 同步官网最新 LoRA** | 刷新目录并切到「最新且缺少」。按作品、类型或底模筛选后，再勾选要下载的卡片。 |
| **作品收藏** | 在本机收藏作品。点「同步收藏作品」查看缺少的新版，也可在导入和比对窗口勾选「只看收藏作品」。 |
| **更新触发词** | 用文件大小和 SHA-256 匹配同版权重，同步两档默认词。工作流及本机手动保存的自定义词继续优先。 |

同步官网目录无需登录。查询版本和同步目录都不消耗下载额度。官网比对窗口最多同时下载两项，点 **停止后续下载** 后，已开始的任务会继续完成。

### 查看进度和续传

打开 **更多 → 下载中心**。下图最后两项分别是失败和暂停的任务，处理方式不同。

![下载中心中已完成、失败和已暂停的任务，失败项可重试或续传，暂停项可继续下载](.github/readme/downloads.webp)

- **已暂停** 选择「继续下载」。暂停单个任务会保留已接收的数据，其他任务继续运行。
- **失败** 先看卡片提示。网络中断可点「重试 / 续传」。服务端支持范围请求且授权有效时，可接着已有进度下载。服务端只提供完整文件时，会从头接收。若官网授权已过期，先核对额度，再决定是否重新申请。
- **校验中** 等待文件大小和 SHA-256 核验完成，再回到槽位选取。关闭下载中心窗口后，当前 ComfyUI 后端进程仍会继续下载。

## 常见问题

| 遇到的情况 | 先检查这里 |
| --- | --- |
| 搜不到节点 | Manager 搜 `heiyao-multi-lora`，画布搜「黑曜Clip LoRa加载器」。重启后仍找不到时检查后端加载日志。 |
| 提示本地缺失 | 核对当前 ComfyUI 的 `models/loras/`，刷新后重选文件。分享工作流时一并说明权重版本和相对路径。 |
| 预览缺少角色词 | 核对文件、启用、非零权重、带词和档位。点「触发词」查看当前档是否有文本。 |
| 预览有词，画面没有变化 | 确认采样器的 `model` 来自黑曜节点，`positive_prompt` 接到正向编码器的 `text`，编码结果接到采样器的 `positive`。 |
| 找不到官网或 Civitai 入口 | 用 `127.0.0.1` 或 `localhost` 打开，确认安装版本。 |
| 提示暂无直连 | 官网对应版本需要登记可校验的独立 `.safetensors` 权重。可在资源详情核对版本和下载方式。 |

## SD 1.5 固定种子对比示例

想单独看出角色和画风各自带来了什么变化？下载 [三组对比工作流](examples/sd15-lora-ab.json)，把 JSON 拖进已安装本节点的 ComfyUI，按下表放好模型并刷新列表。

| 用途 | 本地文件 | 来源 |
| --- | --- | --- |
| SD 1.5 底模 | `models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors` | [Comfy Org](https://huggingface.co/Comfy-Org/stable-diffusion-1.5/blob/main/v1-5-pruned-emaonly-fp16.safetensors) |
| 狗狗角色 | `models/loras/dog_20230627135046-000018.safetensors` | [作者原页](https://civitai.com/models/99586?modelVersionId=106575) · [同一权重文件](https://huggingface.co/ArrayCats/LoRA-1.5/resolve/main/D-%E8%99%9A%E6%8B%9F%E8%A7%92%E8%89%B2/%E5%8A%A8%E7%89%A9/dog_20230627135046-000018.safetensors) |
| 水彩风格 | `models/loras/fladdict-watercolor-sd-1-5.safetensors` | [Fladdict](https://huggingface.co/fladdict/watercolor/blob/main/fladdict-watercolor-sd-1-5.safetensors) |

运行一次即可在输出目录的 `heiyao-lora-ab/` 里看到三张图。三组都用种子 `274829741`、512 × 512 画布，以及相同的场景、负向提示词和采样参数。

| A · 底模 | B · 加角色 | C · 再加画风 |
| --- | --- | --- |
| 两个槽位都关闭 | 狗狗角色 `0.8` | 狗狗角色 `0.8` ＋ 水彩 `0.65` |

先对比 A 和 B，再对比 B 和 C。想换场景时，记得把同一句新场景词填入三组。

## 更新与数据

在 Manager 中找到 `heiyao-multi-lora` 检查更新。更新后重启 ComfyUI，刷新浏览器。

自定义触发词和官网设备身份写在 ComfyUI 用户目录下的 `__personal_lora` 中，独立于节点包目录。旧版配置仍在原插件目录时，新版首次加载会迁移现有文件。已在用户目录保存的值优先。

<details>
<summary>旧版头部预设如何迁移？</summary>

首次升级时，旧头部预设会复制到 `head_presets.json`。旧版自动复制的简短词以内容识别，同名且与简短默认值完全一致的非空记录会恢复为回退。其他头部词以及明确留空的记录会保留。若需要让头部档使用一份相同但独立的文本，可在头部档重新保存。旧文件 `head_triggers.json` 可用于核对原始内容。

</details>

## 发布

<details>
<summary>维护者说明 · 官网权重登记和节点发布</summary>

新 LoRA 在官网详情登记权重版本、文件名、字节数和 SHA-256，每个权重版本使用独立的官网资源 ID。节点随包携带 `data/heiyao_verified_weights.json`，用于识别缺少官网登记的旧资源及工作流。

需要在线分发的功能更新通过本地验证后，递增 `pyproject.toml` 的版本号并提交到 `main`。在 GitHub Actions 运行 `Publish to Comfy Registry` 发布相同版本。该工作流使用仓库的 `REGISTRY_ACCESS_TOKEN` Secret。Registry 版本激活后，在 Manager 检查更新、安装并重启验证。 [Comfy Registry 发布指南](https://docs.comfy.org/registry/publishing)

</details>

[黑曜资源官网](https://openheiyao.top/) · [查看完整图文手册](https://openheiyao.top/heiyao-multi-lora.html) · [返回安装与接线](#安装与接线)
