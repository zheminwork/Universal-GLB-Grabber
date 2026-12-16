# Universal GLB Grabber / 通用 GLB 抓取工具

从公开网页和资源链接中发现 glTF 模型，并统一输出为单文件 `.glb`。

Find glTF models in public web pages and asset URLs, then save them as self-contained `.glb` files.

## 支持范围 / Supported workflows

- 直接 `.glb` 链接：下载并校验 GLB 2.0。
  Direct `.glb` URLs: download and validate GLB 2.0.
- 直接 `.gltf` 链接：下载外部 `.bin`、贴图或 data URI，并封装为单个 GLB。
  Direct `.gltf` URLs: fetch external buffers, textures, and data URIs, then package them into one GLB.
- 普通网页：扫描 HTML 和最多 20 个外链 JavaScript 中的 `.glb` / `.gltf` 地址。
  Web pages: scan HTML and up to 20 linked JavaScript files for `.glb` / `.gltf` URLs.
- IKEA：快速扫描找不到模型时，检查该商品的公开轻量预览 GLB（不代表最高画质）。
  IKEA: if quick scan finds no model, check for a public lightweight preview GLB (not necessarily the highest-quality asset).
- 浏览器捕获：在独立的 Edge、Chrome 或 Chromium 窗口打开网页，点击 3D 预览；工具从实际网络响应中识别和验证完整的 GLB，即使链接没有扩展名。
  Browser capture: open the page in a separate Edge, Chrome, or Chromium window and click the 3D preview. The tool validates complete GLBs from network responses, even when the URL has no extension.
- Vitra / Emersya：解析 SKU、项目资源和 Emersya 网格二进制，再转换为 GLB。
  Vitra / Emersya: resolve SKUs, project assets, and Emersya mesh binaries, then convert them to GLB.
- IKEA 等返回 HTTP 403 的公开页面：自动使用 Windows `curl.exe` 和浏览器请求头重试。
  Public pages such as IKEA that return HTTP 403: retry automatically with Windows `curl.exe` and browser headers.
- 多个候选资源：显示格式、Draco 状态和高/中/低质量标签。
  Multiple assets: show format, Draco status, and high/medium/low quality labels.

## 使用方法 / Usage

想在当前 Chrome 标签页直接抓取？见 [Chrome 插件 / Chrome extension](chrome-extension/README.md)。

双击 `UniversalGLBGrabber.exe`，粘贴网页、GLB 或 glTF 链接，然后按提示选择资源。

Double-click `UniversalGLBGrabber.exe`, paste a web page, GLB, or glTF URL, then select an asset when prompted.

```powershell
UniversalGLBGrabber.exe "https://example.com/product"
UniversalGLBGrabber.exe "https://example.com/model.gltf" -o output
UniversalGLBGrabber.exe "https://example.com/product" --list
UniversalGLBGrabber.exe "https://example.com/product" --candidate 2
UniversalGLBGrabber.exe "https://example.com/product" --browser --capture-seconds 90
UniversalGLBGrabber.exe "https://www.ikea.com/gb/en/p/palycke-clip-on-hook-rack-80541155/"
UniversalGLBGrabber.exe "https://www.ikea.com/gb/en/p/palycke-clip-on-hook-rack-80541155/" --blender-compatible
UniversalGLBGrabber.exe --convert "model.glb"
UniversalGLBGrabber.exe "https://www.vitra.com/en-gb/product/details/panton-chair" --sku 44003500
```

## 参数 / Options

```text
-o, --output PATH    输出文件夹或 .glb 路径 / Output folder or .glb path
--list               只列出资源 / List assets without downloading
--candidate N        选择第 N 个资源 / Select asset N (1-based)
--no-scripts         不扫描外链 JavaScript / Do not scan linked JavaScript
--browser            独立浏览器捕获模式 / Separate browser capture mode
--auto-3d            尝试点击常见 3D 按钮，需 --browser / Try standard 3D button; requires --browser
--capture-seconds N  最长捕获 1–300 秒（默认 45）/ Maximum capture window, 1–300 seconds (default 45)
--full-capture       等待完整捕获时长 / Wait for the full capture window
--blender-compatible 解压 Draco、WebP 转 PNG / Decode Draco, convert WebP to PNG
--convert FILE       离线将本地 GLB 另存为兼容版 / Convert a local GLB to a separate compatible copy
--sku CODE           Vitra/Emersya 商品编号 / Vitra/Emersya article code
--filter REGEX       筛选 Emersya 网格名 / Filter Emersya geometry names
--scale VALUE        Emersya 坐标比例 / Emersya coordinate scale
--timeout SECONDS    网络超时，默认 45 秒 / Network timeout, default 45 seconds
--version            显示版本 / Show version
```

## 输出 / Output

- 标准网页或链接模式：`模型名.glb` 和同名 `.json` 报告。
  Standard page or URL mode: `model.glb` and a matching `.json` report.
- Emersya 模式：GLB、`extraction_report.json`、说明文件和 `raw/` 原始资源。
  Emersya mode: GLB, `extraction_report.json`, a readme, and original assets under `raw/`.

## 浏览器模式 / Browser mode

双击 EXE 时选「2」，或从终端传入 `--browser`。在新窗口中点击商品页的 3D 按钮；也可用 `--auto-3d` 尝试自动点击。最后一次捕获约 2 秒后开始导出。只有一个候选时自动保存，有多个时在终端选编号。GLB 和报告写入后，工具会自动关闭自己打开的浏览器；如果转换失败，会显示错误，不会显示「完成」。

Choose “2” or pass `--browser`. Click the page’s 3D button in the new window, or try `--auto-3d`. Export starts about two seconds after the last model is captured. A single candidate is saved automatically; choose a number in the terminal if there is more than one. The tool closes its own browser after writing the GLB and report. A failed conversion shows an error, not “Completed”.

如果模型分批加载，使用 `--full-capture` 等待完整时长；`--list` 和 `--candidate` 也使用完整捕获时长。无交互终端捕获到多个候选时，需要指定 `--candidate`。

For staggered loading, use `--full-capture` to wait for the whole window. `--list` and `--candidate` also use the full window. In non-interactive terminals, use `--candidate` when more than one asset is found.

Windows EXE 已包含 Playwright 驱动，需要电脑上有 Edge 或 Chrome。源码版本的安装和构建命令：

The Windows EXE includes the Playwright driver and uses an installed copy of Edge or Chrome. To run from source or build:

```powershell
python -m pip install -r requirements.txt
python universal_glb_grabber.py "https://example.com/product" --browser
python -m pip install pyinstaller
.\build_exe.ps1
```

新 EXE 默认输出到 `release-local/`，不覆盖仓库内旧的 `dist/` 文件。若从源码运行时未安装 Edge 或 Chrome，可运行 `python -m playwright install chromium`。

New EXEs build into `release-local/` by default without overwriting legacy `dist/` files. When running from source without Edge or Chrome, you can run `python -m playwright install chromium`.

## Blender 兼容导出 / Blender-compatible export

双击 EXE 后粘贴商品链接并选择「Blender 兼容」（交互默认）。已有 GLB 可直接粘贴本地路径，或使用 `--convert`，默认在原文件旁生成 `模型名 - Blender.glb`，无需联网。命令行抓取默认保留原始格式，传入 `--blender-compatible` 才转换。

Paste a product URL in the EXE and choose “Blender compatible” (interactive default). For an existing GLB, paste its local path or use `--convert`; the offline conversion saves `model - Blender.glb` alongside the original by default. Command-line downloads preserve the original format unless `--blender-compatible` is passed.

兼容模式解压有索引的 Draco 三角网格，并将内嵌 WebP 贴图转成 PNG。不会提升轻量预览的几何或贴图精度。遇到不支持的 Meshopt、BasisU 或 AVIF 会报错，不会把原版误标为兼容版。

Compatibility mode decodes indexed Draco triangles and converts embedded WebP textures to PNG. It does not improve the source preview’s mesh or texture resolution. Unsupported Meshopt, BasisU, and AVIF inputs produce an error rather than being mislabeled as compatible.

转换依赖 / Conversion dependencies: [DracoPy](https://github.com/seung-lab/DracoPy), [NumPy](https://numpy.org/), [Pillow](https://python-pillow.org/).

## 限制 / Limitations

- 不绕过登录、付费墙、DRM、验证码、签名 URL 或访问控制。
  Does not bypass logins, paywalls, DRM, CAPTCHAs, signed URLs, or access controls.
- 浏览器模式仅检测浏览器正常收到的完整 HTTP(S) GLB 响应；不捕获纯内存生成的 Blob、分段下载、WebSocket 数据或重新组装后的网格。
  Browser mode detects complete GLB responses normally received over HTTP(S); it does not capture in-memory-only blobs, partial responses, WebSocket payloads, or reconstructed meshes.
- 原始模式保留已有的 Draco/Meshopt 等扩展；兼容模式不保证支持所有 glTF 扩展。
  Original mode preserves extensions such as Draco and Meshopt; compatibility mode does not guarantee support for every glTF extension.
- Emersya 的 Draco 压缩私有网格会明确报错，不会生成损坏模型。
  Draco-compressed private Emersya meshes are reported explicitly; corrupt output is never written.
- 不转换 FBX、OBJ、USDZ 等非 glTF 格式。
  FBX, OBJ, USDZ, and other non-glTF formats are not converted.

请仅下载和使用你有权取得的模型，并遵守来源网站及权利人的条款。

Only download and use models you are authorised to access, and follow the source website's and rights holder's terms.
