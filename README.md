# SeerSkin Studio — 免费开源赛尔号换肤与自制皮肤工作台

![SeerSkin Studio Banner](web/static/notice_banner.jpg)

> 联合制作：**Minakami佑栖** × **哈基米（Gemini）** ｜ 开源协议：MIT  
> 成品下载：**[前往 Releases 下载单文件无黑窗 `SeerSkinStudio.exe`](https://github.com/MinakamiYuqi/SeerSkin-Studio/releases/latest)**（免安装 Python，双击即用）

纯 Python + `UnityPy` + `Pillow` + `pywebview` 独立开发的 PC 本地换肤与自制皮肤工作台。全程本地离线运行，仅读写本地 YooAsset 资源文件，不读写游戏内存、不触碰网络协议。

---

## 核心特性

- **自由换肤与双形态联动**：支持原皮、皮肤、特殊形态自由互换；自动识别变形精灵（含新出变形精灵与皮肤）并支持一键联动替换变形前后两套模型，同步替换精灵头像。
- **本地实时精灵图鉴**：直接解析本地 `ConfigPackage/monsters.bytes`（6,700+ 精灵中文名与形态信息）及 `DefaultPackage` 头像，游戏每周更新后自动同步。
- **60FPS 动画实时预览**：内置 HTML5 Canvas 骨骼动画播放器，直接渲染 `SwfClipAsset` 全部动作（**待机 / 物攻 / 特攻 / 属性 / 受击 / 变形**），支持缩放拖拽、逐帧步进，以及不写游戏实时试看工坊部件与作者自制皮肤。
- **自制皮肤工坊**：
  1. **自动部件拆解（推荐）**：读取游戏自带 `SwfClipAsset` UV 坐标或 Spine `.atlas`，将大图精准拆分为独立小部件 PNG（自动区分本体核心与技能特效），改完后一键无损拼回进游戏。
  2. **整张图集导出 / 回填**：导出精灵完整 4K/8K `Texture2D` 图集 PNG，用 PS 修改后一键回填。
  3. **导入自定义 `.bundle` 模型**：自动重定位 `AssetBundle.m_Container` 并装入目标精灵。
  4. **自定义 PNG 头像注入**：任意 PNG/JPG/WebP 自动缩放为 200×200 RGBA32 写回 `DefaultPackage`。
  5. **✨ 作者自制**：内置 3 款原创奶龙魔改皮肤（采用无损差异补丁合成，支持先试看动画再一键生效，含专属 200×200 头像）：
     - **奶龙·天奔流·东辉（`#4422`）** — 22 个精修部件（含 14 枚正立大笑蓝焰奶龙火球）
     - **奶龙·宿命的对决·盖亚（`#1400727`）** — 23 个精修部件（含星云大笑捂肚皮奶龙法相）
     - **奶龙·始皇帝·嬴政（`#4468`）** — 7 个精修部件（含帝冕奶龙与大笑小金奶龙传国玉玺）
- **多形态改调用**：支持修改 `ConfigPackage` 的 `monsters.bytes`（`RealId` / `Transform`）与 `pet_skin_poly`（含帝皇之戎 `#4950` 快捷模板与通用改调用）。
- **安全保障**：写前检测游戏进程、首次修改按内容哈希自动备份官方原包、支持单只/一键逐字节还原、周更方案一键重施、5 包官方一致性并发只读体检。

---

## 快速使用

### 方式一：直接下载成品（推荐）
1. 前往本仓库 **[Releases 页面](https://github.com/MinakamiYuqi/SeerSkin-Studio/releases/latest)** 下载 `SeerSkinStudio.exe`。
2. 放在任意英文或中文文件夹中双击运行（单文件无黑窗，首次启动会自动检测 `NewSeer` 游戏目录）。
3. 写入皮肤前请先关闭赛尔号客户端，替换完成后重启游戏生效；备份与导出品均保存在 EXE 同级 `userdata/` 目录，随时可点左下角「一键全部还原官方」。

### 方式二：源码运行
```powershell
git clone https://github.com/MinakamiYuqi/SeerSkin-Studio.git
cd SeerSkin-Studio
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe app.py                 # 原生 Edge WebView2 桌面窗口
.\.venv\Scripts\python.exe app.py --browser       # 使用系统默认浏览器打开
.\.venv\Scripts\python.exe app.py --game <目录>   # 指定游戏目录（支持测试副本）
```

### 自行打包单文件无黑窗 EXE
```powershell
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean SeerSkinStudio.spec
```
成品位于 `dist\SeerSkinStudio.exe`。

---

## 免责声明
本工具仅用于本地客户端视觉资源自定义与学习研究，不修改任何网络通信数据与游戏数值，一切换肤效果仅在本地可见。请勿用于商业用途。
