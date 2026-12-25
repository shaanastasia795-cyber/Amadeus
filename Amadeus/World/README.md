# 实验室场景与光照 · Amadeus 1.0.1

在 [v1.0.1 发布页](https://github.com/shaanastasia795-cyber/Amadeus/releases/tag/v1.0.1) 选择 `Amadeus-v1.0.1-Blender.zip`。只看桌面版时无需下载此包。在程序中选择「进入 Lab」，使用太阳或月亮按钮切换光照。

## 在 Blender 中编辑

解压到一个空目录，用 Blender 5.2.6 LTS 打开 `Amadeus/World/blender/Future_Gadget_Lab.blend`。直接打开工程即可编辑几何体、材质、灯光、世界环境和相机，无需执行脚本。41 张贴图已内嵌。可在场景列表切换机位与时间，使用 Cycles 渲染模式或 F12 查看光照。这个工程只包含房间及其环境，角色在程序中由 Live2D 另外合成。

| 场景 | 可编辑内容 | 程序使用的光照图 |
| --- | --- | --- |
| 01 夏风 | 走向窗边，日景灯光 | `day.jpg` |
| 02 余热 | 进入实验间，共用日景灯光 | 共用日景 |
| 03 不眠 | 夜间实验，独立夜景灯光 | `night.jpg` |
| 04 取景册 | 18 个固定机位，共用日景灯光 | 共用日景 |
| 05 金色斜阳 | 独立的夕照和体积散射 | `amber.jpg` |

主程序按本机时间在 7 点至 17 点使用午后光照，5 点至 7 点、17 点至 19 点使用夕照，其余时间使用深夜。用户也可手动选择。室内静态光照使用三张 4096 × 4096 的烘焙图。日间和黄昏各有一张天空全景，夜空在着色器中计算。小物件、角色的实时着色和光照切换逻辑位于源码 `Amadeus/web/lab/scene.js`。

## 资源包布局

- `Amadeus/World/blender/` 包含可编辑工程和这份说明。
- `Amadeus/web/lab/assets/` 包含 `architecture.glb`、`details.glb`、上述三张室内光照图、`sky-day.jpg`、`sky-amber.jpg` 和 `poster.png`。这些是桌面包实际使用的八个场景资源。已通过 `restore_assets.py` 恢复资源的开发者只需另取 `blender` 文件夹。

要在源码中使用时，按原相对位置放置文件。若已修改本地素材，请先备份并避免覆盖。只改动 .blend 不会自动改变已编译的桌面程序。

## 从工程导出

以下命令需要源码中的 `Amadeus/World` 脚本。以仓库根目录为起点，按本机位置修改 Blender 路径。先复制一份工程与资源作备份。导出会改写 `web/lab/assets` 中的对应文件。烘焙和天空脚本按 NVIDIA OptiX 环境配置，其他硬件需要先适配设备选项。

```powershell
Set-Location .\Amadeus
$blender = 'D:\Apps\Blender\blender.exe'
$scene = (Resolve-Path .\World\blender\Future_Gadget_Lab.blend).Path
& $blender -b --factory-startup --disable-autoexec $scene --python-exit-code 1 -P World\bake.py -- 4096 48 day amber night
& $blender -b --factory-startup --disable-autoexec $scene --python-exit-code 1 -P World\details.py
& $blender -b --factory-startup --disable-autoexec $scene --python-exit-code 1 -P World\sky.py
```

先用 `bake.py` 导出主体网格和三张光照贴图，再用 `details.py` 导出其余物件和动画，最后用 `sky.py` 生成天空。只需导出细节时，可把第一条命令末尾参数改为 `-- 0`，先生成 `World/build/baked.json`。海报使用资源包中提供的静帧，不由这三个脚本生成。

修改完成后在 `Amadeus` 目录用 `.\.venv\Scripts\python.exe run.py --lab` 预览。桌面版需另行构建。如需重打包 Three.js，在 `World` 目录依次运行 `npm ci` 和 `npm run bundle`。

场景、贴图和作品元素的使用范围见 [素材使用说明](../../ASSETS.md) 和 [第三方说明](../../THIRD_PARTY.md)。本项目原创烘焙、导出脚本依 [GPL v3](../../LICENSE) 提供。
