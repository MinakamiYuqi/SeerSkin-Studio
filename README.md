# SeerSkin Studio — 免费开源赛尔号换肤与自制皮肤工作台（PC + Android）

![SeerSkin Studio Banner](web/static/notice_banner.jpg)

> 联合制作：**Minakami佑栖** × **哈基米（Gemini）** ｜ 开源协议：MIT  
> 当前版本：**PC `v1.4.3`** ｜ **Android `v1.1.9`**  
> 成品下载：**[前往 Releases 下载 PC 单文件 EXE 与 Android 原生 APK](https://github.com/MinakamiYuqi/SeerSkin-Studio/releases/latest)**

独立开发的 **PC（Windows）+ 手机（Android）** 双端本地换肤与自制皮肤工作台。全程本地离线运行，仅读写本地 YooAsset 资源文件，不读写游戏内存、不触碰网络协议。

---

## PC 桌面版核心特性（Windows）

- **自由换肤与双形态联动**：支持原皮、皮肤、特殊形态自由互换；自动识别变形精灵（含新出变形精灵与皮肤）并支持一键联动替换变形前后两套模型，同步替换精灵头像。
- **本地实时精灵图鉴**：直接解析本地 `ConfigPackage/monsters.bytes`（6,700+ 精灵中文名与形态信息）及 `DefaultPackage` 头像，游戏每周更新后自动同步；清晰区分模型类型（传统模型 / `Spine已缓存` / 复用本体 / 未缓存）。
- **FTRuntime / Spine 4.0 双引擎 60FPS 动画实时预览**：内置 HTML5 Canvas 与离线 Spine 4.0 WebGL 双引擎播放器，支持传统 `SwfClipAsset` 与次世代 `SkillTimeline Spine 4.0` 精灵（如 `#4000 薇尔诗`、`#1400837 于生命中得见·薇尔诗`、`#1400871 直至烈阳升起·帝皇之戎`、`#2900871` 变形后等）全动作预览（**待机 / 物攻 / 特攻 / 属性 / 受击 / 变形**）、双形态一键切换、内嵌 `Range 206` 1080p 技能演出视频播放器，以及不写游戏实时试看工坊部件与作者自制皮肤。
- **自制皮肤工坊**：
  1. **自动部件拆解（推荐）**：读取游戏自带 `SwfClipAsset` UV 坐标或 Spine `.atlas`（自动处理 `90°/270°/180°` 正立旋正与预乘 Alpha 双向转换），将大图精准拆分为独立小部件 PNG（自动区分本体核心与技能特效），改完后一键无损拼回进游戏。
  2. **整张图集导出 / 回填**：导出精灵完整 4K/8K `Texture2D` 图集 PNG，用 PS 修改后一键回填。
  3. **导入自定义 `.bundle` 模型**：自动重定位 `AssetBundle.m_Container` 并装入目标精灵。
  4. **自定义 PNG 头像注入**：任意 PNG/JPG/WebP 自动缩放为 200×200 RGBA32 写回 `DefaultPackage`。
  5. **🎬 技能演出视频 & 无损倍速（v1.4.x 新增）**：自动扫描并管理全部 **10 支**原生 `.mp4` 技能/过场演出视频，支持在线播放、导出、自定义 `.mp4` 替换与选择性还原；支持 **0.25x–10x 零重编码原地倍速**（单只或一键全员加速/原速恢复），同步缩放 `SkillTimeline` 轨道、`m_InfiniteClip` 录制动画、`m_StreamedClip` 曲线与融合时长，并锁定 `FixedLength` 总时长，播完即停无多余卡顿，基于官方原包计算反复调速零漂移。
  6. **✨ 作者自制**：内置 3 款原创奶龙魔改皮肤（采用无损差异补丁合成，支持先试看动画再一键生效，含专属 200×200 头像）：
     - **奶龙·天奔流·东辉（`#4422`）** — 22 个精修部件（含 14 枚正立大笑蓝焰奶龙火球）
     - **奶龙·宿命的对决·盖亚（`#1400727`）** — 23 个精修部件（含星云大笑捂肚皮奶龙法相）
     - **奶龙·始皇帝·嬴政（`#4468`）** — 7 个精修部件（含帝冕奶龙与大笑小金奶龙传国玉玺）
- **多形态改调用**：支持修改 `ConfigPackage` 的 `monsters.bytes`（`RealId` / `Transform`）与 `pet_skin_poly`；内置 **跨架构 `#4950 帝皇之戎 → #1400871 直至烈阳升起·帝皇之戎` 快捷模板**，自动向 `DefaultPackage` 注入 5 条 `Assets/SkillTimeline/Effects/4950/*.prefab` 路由别名，未拥有皮肤时变形前后双形态均可完整播放次世代动作与 1080p 演出视频，一键还原 100% 字节级无残留。
- **🍡 苏摩（团子）全能工坊**：
  - 实时解析 `dango.bytes` / `SomuaModelConfig.bytes`，支持 **73 套独立团子 Spine 与 68 张大作战 `512×407` 立绘**自由互换、自定义立绘与独立团子 Spine 贴图注入。
  - **大作战总骨架全员自定义贴图与拆件工坊（v1.4.3 新增）**：覆盖 `somuamodel` 全部 **68 只苏摩（含全部 12 只大作战专属新苏摩与多页贴图 `#4169 弑序神罗`）**，支持自动解预乘整页 PNG 导出/预乘回填、按 `.atlas` 自动转正拆解独立部件与动画实时试看，并可与 9 部件 DIY 混血无冲突共存及单条无损还原。
  - 内置离线 **Spine 4.0 WebGL** 播放器，支持 60FPS 全动作预览（总骨架 6 动作 × 5 表情叠加）与一键导出 **透明高清循环 GIF 表情包 / 透明 PNG**（含 3 种浮空聊天气泡）。
  - **9 部件「贴贴混血」DIY 捏团子**：模拟亲代遗传、全图鉴盲盒、自由拼装、本地预设分享码库，支持一键覆写总骨架 `somua.skel`（自动内联 `LinkedMesh` 零错位）。
  - 可视化编辑 300 条随机台词（`dangoAction.bytes`）与 15 条事件文案（`dangoStory.bytes`）。
- **🃏 群星牌全系换肤**：支持 **3D 棋盘（4 套）**、**小小精灵（24 位）**、**卡牌卡面与 26 款官方异画**（完整同步史诗箔金材质与传说动态 Spine 皮肤）、**55 位赛尔（52 套动态 Spine + 卡面/头像）** 自由互换与自制图片注入。
- **🎭 小小精灵工坊（v1.3.x 持续增强）**：
  1. **全景档案 & UI 4 图**：完整展开 24 位小小精灵的 6 大组件，4 槽位 UI 贴图（96/96 全图正常渲染）支持单图直替、导出与原地还原。
  2. **动作预览 & 透明 GIF 表情包**：支持 24 位小小精灵（含 `lingshenSPcelebrate` 胜利演出，已修正 Spine 4.0 `rotate: 270` UV 错位）与群星牌赛尔动态 Spine 双池 60FPS 预览（高亮小火猴 `walk` 原地跑步循环），一键导出 QQ 透明高清 GIF / PNG。
  3. **部件拆图 & 贴图魔改**：按 `.atlas` 自动拆出正立部件，支持单件替换与「不写游戏实时试看」，满意后一键拼回写入。
  4. **试音室 & 大招影院**：4 支原生 H.264 `.mp4` 流式预览（`HTTP Range 206`）/ 导出 / 替换 / 原地还原；**73/73** 条 CV 与 SFX 语音全部可播可导出（自动修正官方配表 12 处旧键名并暴露阿克希亚对阵雷伊 **4 条隐藏彩蛋语音**），支持纯 Python PCM16 FSB5 无损替换 / 原地还原，及 `autoCardVideo.bytes` 配音备注编辑。
  5. **顶配 DIY 组装台 & 预设库**：支持任意小小精灵混搭外观骨骼 + 12 款传说/史诗特效母板壳（**Timeline Meta 外链重连，待机/走动/攻击/特殊动作/特效全同步**）+ 无损 `.skel` 动作别名克隆（下拉仅列官方原版 `native_animations`）+ 预设/自定义 `.mp4` 视频 + **虚拟 CV 包配音克隆** + 预设分享码库。
- **全系生效状态检测与周更护航**：左侧独立 **`📟 运行日志`** 页面（支持一键复制、滚动与清空）；写前检测游戏进程、首次修改按内容哈希自动备份官方原包、实时校验清单哈希并展示 `🟢 已生效 / ⚠️ 未生效`、支持单条/一键强制重载、启动自动无感恢复未生效换肤、一键逐字节还原，以及 5 包官方一致性并发只读体检。

---

## Android 手机版核心特性（原生 Kotlin + C++ JNI）

- **免强制安装 Shizuku（4 通道智能授权 + 自动抓端口秒连）**：内置本机无线调试 ADB 客户端（基于 `libadb-android`），升级为 **无 PTY 原生 `exec:sh` 管道 + 单次非交互 `shell:<cmd>` 自动兜底** 与 **双 mDNS 自动发现**——首次通知栏免分屏输入 6 位配对码即可完成配对，后续只需打开「无线调试」开关即可自动捕获最新端口秒连；同时自动兼容 **Shizuku**、**Root (`su`)** 及 **Android 10 及以下直读模式**。
- **🎬 技能演出视频倍速 & `720p·30fps` 流畅重编码（v1.1.0–v1.1.4）**：支持 10 支技能/过场演出视频 `0.25x–10x` 倍速与自定义 `.mp4` 替换，默认使用原生 `MediaExtractor + MediaCodec + EGL + MediaMuxer` 真正抽帧重编码为 **`720p·30fps` + `moov` 前置**（含模拟器 EGL 兼容回退），彻底避免高倍速超帧导致安卓/模拟器卡顿与残影；同步缩放 `SkillTimeline` 录制轨道、固定总时长与 `preloadTime`，未缓存视频自动从官服 CDN 拉取并校验 MD5，自动识别旧版无损包支持一键升级。
- **🧬 跨架构多形态改调用（v1.1.0+）**：支持修改 `ConfigPackage` 的 `monsters.bytes` 与 `pet_skin_poly`，内置 **帝皇之戎 `#4950 → #1400871`（变形后 `#2900871`）** 快捷模板并自动注入 5 条 `Assets/SkillTimeline/Effects/4950/*.prefab` 演出路由，变形前后双形态均可完整演出。
- **原生 C++ 多核 ASTC / LZ4 引擎**：内置 ARM 官方 `astc-encoder`（NEON / SSE4.1 硬件加速）与 `LZ4` 原生库（`arm64-v8a` 真机 + `x86_64` 模拟器双架构），手机端 **~4 秒**即可完成 4K `ASTC_5x5` 图集解码、无损合成与回编，以及 200×200 `ASTC_6x6` 头像写入。
- **完整移植核心玩法**：
  - 实时解析手机本地 `ConfigPackage/monsters.bytes`（6,784 只精灵）与缓存状态（图鉴新增 `Spine演出` 筛选），支持自由换肤、双形态自动联动与同步换头像。
  - 自制工坊支持相册选图一键注入自定义头像 / 整张图集，内置与 PC 端同步的 3 款 **✨ 作者自制** 奶龙魔改皮肤。
  - 首次修改自动保存官方原包备份，写入前自动停止游戏进程；「已生效」支持实时校验清单哈希（区分普通换肤与视频倍速）、单条/一键强制重载，随时「一键全部还原官方」（逐字节 SHA-256 一致）。

---

## 快速使用

### 方式一：直接下载成品（推荐）
- **Windows PC**：前往 **[Releases 页面](https://github.com/MinakamiYuqi/SeerSkin-Studio/releases/latest)** 下载 `SeerSkinStudio.exe`（当前 Latest Release 为 `v1.4.2`；`v1.4.3` 源码已同步 `main`），放任意目录双击即用（单文件无黑窗，首次启动自动检测 `NewSeer` 目录）。
- **Android 手机 / 模拟器**：在 **[Releases 页面](https://github.com/MinakamiYuqi/SeerSkin-Studio/releases/latest)** 下载 `SeerSkinStudio-Android-v1.1.9.apk` 安装。
  - **真机免装 Shizuku（推荐）**：打开软件进入「权限设置」→ 若从未开过开发者模式，先按内置引导点击「前往关于本机」连点 7 下版本号开启；随后点击蓝色按钮 **「免分屏：通知栏配对 / 自动连接」** → 开启「无线调试」开关（**已配对过的手机通知栏会自动捕获最新端口秒连，无需输码**；首次配对点「使用配对码配对设备」，不用分屏、不用关弹窗，直接下拉手机通知栏输入 6 位配对码发送即可自动连接）。若已装 Shizuku 或已 Root 会自动直连，模拟器默认自动直连 `5555` 端口。
  - 提示：仅对本地已缓存的精灵模型生效；未缓存精灵先在游戏内图鉴查看一次即可自动缓存。

#### 常见手机开启「开发者模式」与「无线调试」速查表

> 💡 开启「无线调试」时手机必须**已连接 Wi-Fi**（仅用移动数据时系统会置灰该开关）；开发者模式开启一次后永久保留，无需重复操作。

| 手机品牌 / 系统 | 开启「开发者模式」路径（连点 7 次） | 开启「无线调试」位置 |
| --- | --- | --- |
| **小米 / 红米（HyperOS / MIUI）** | `设置 → 我的设备 → 全部参数与信息 → 连点「OS 版本 / MIUI 版本」7 次` | `设置 → 更多设置 → 开发者选项 → 无线调试`（如配对后无权限，可顺手开启「USB调试（安全设置）」） |
| **OPPO / 一加 / 真我（ColorOS）** | `设置 → 关于本机 → 版本信息 → 连点「版本号」7 次` | `设置 → 系统与更新（或 其他设置）→ 开发者选项 → 无线调试` |
| **vivo / iQOO（OriginOS）** | `设置 → 系统管理 → 关于手机 → 版本信息 → 连点「软件版本号」7 次` | `设置 → 系统管理 → 开发者选项 → 无线调试` |
| **华为 / 荣耀（HarmonyOS / MagicOS）** | `设置 → 关于手机 → 连点「版本号」7 次` | `设置 → 系统和更新 → 开发人员选项 → 无线调试` |
| **三星（OneUI）** | `设置 → 关于手机 → 软件信息 → 连点「编译编号」7 次` | `设置` 最底部 `开发者选项 → 无线调试` |
| **原生安卓 / Pixel / 模拟器** | `设置 → 关于手机 / 平板电脑 → 连点「版本号」7 次` | `设置 → 系统 → 开发者选项 → 无线调试`（MuMu 等模拟器通常免配对，直接自动连接） |

### 方式二：PC 源码运行与打包
```powershell
git clone https://github.com/MinakamiYuqi/SeerSkin-Studio.git
cd SeerSkin-Studio
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe app.py                 # 原生 Edge WebView2 桌面窗口
.\.venv\Scripts\python.exe app.py --browser       # 使用系统默认浏览器打开
.\.venv\Scripts\python.exe app.py --game <目录>   # 指定游戏目录（支持测试副本）
```

自行打包 PC 单文件无黑窗 EXE：
```powershell
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean SeerSkinStudio.spec
```
成品位于 `dist\SeerSkinStudio.exe`。

### 方式三：Android 端自行编译
项目源码位于 `android/`（需要 JDK 17、Gradle 8.10+、Android SDK API 35、NDK 27 与 CMake 3.22+；Windows 下若项目路径含非 ASCII 中文字符，建议通过纯 ASCII 路径或 `mklink /J` 软链目录编译）：
```powershell
cd android
gradle assembleRelease
```
成品位于 `android\app\build\outputs\apk\release\app-release-unsigned.apk`（配合 `apksigner` 签名后即可安装）。

---

## 免责声明
本工具仅用于本地客户端视觉资源自定义与学习研究，不修改任何网络通信数据与游戏数值，一切换肤效果仅在本地可见。请勿用于商业用途。
