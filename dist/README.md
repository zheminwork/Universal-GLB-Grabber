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
- Vitra / Emersya：解析 SKU、项目资源和 Emersya 网格二进制，再转换为 GLB。
  Vitra / Emersya: resolve SKUs, project assets, and Emersya mesh binaries, then convert them to GLB.
- IKEA 等返回 HTTP 403 的公开页面：自动使用 Windows `curl.exe` 和浏览器请求头重试。
  Public pages such as IKEA that return HTTP 403: retry automatically with Windows `curl.exe` and browser headers.
- 多个候选资源：显示格式、Draco 状态和高/中/低质量标签。
  Multiple assets: show format, Draco status, and high/medium/low quality labels.

## 使用方法 / Usage

双击 `UniversalGLBGrabber.exe`，粘贴网页、GLB 或 glTF 链接，然后按提示选择资源。

Double-click `UniversalGLBGrabber.exe`, paste a web page, GLB, or glTF URL, then select an asset when prompted.

```powershell
UniversalGLBGrabber.exe "https://example.com/product"
UniversalGLBGrabber.exe "https://example.com/model.gltf" -o output
UniversalGLBGrabber.exe "https://example.com/product" --list
UniversalGLBGrabber.exe "https://example.com/product" --candidate 2
UniversalGLBGrabber.exe "https://www.vitra.com/en-gb/product/details/panton-chair" --sku 44003500
```

## 参数 / Options

```text
-o, --output PATH    输出文件夹或 .glb 路径 / Output folder or .glb path
--list               只列出资源 / List assets without downloading
--candidate N        选择第 N 个资源 / Select asset N (1-based)
--no-scripts         不扫描外链 JavaScript / Do not scan linked JavaScript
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

## 限制 / Limitations

- 不绕过登录、付费墙、DRM、验证码、签名 URL 或访问控制。
  Does not bypass logins, paywalls, DRM, CAPTCHAs, signed URLs, or access controls.
- 仅在浏览器运行时通过加密、WebSocket 或私有 API 生成的地址，静态扫描可能无法发现。
  Assets generated only at runtime through encryption, WebSockets, or private APIs may not be found by static scanning.
- 标准 GLB 中已有的 Draco/Meshopt 数据会原样保留；工具不负责解压这些扩展。
  Existing Draco/Meshopt data in standard GLBs is preserved; this tool does not decompress those extensions.
- Emersya 的 Draco 压缩私有网格会明确报错，不会生成损坏模型。
  Draco-compressed private Emersya meshes are reported explicitly; corrupt output is never written.
- 不转换 FBX、OBJ、USDZ 等非 glTF 格式。
  FBX, OBJ, USDZ, and other non-glTF formats are not converted.

请仅下载和使用你有权取得的模型，并遵守来源网站及权利人的条款。

Only download and use models you are authorised to access, and follow the source website's and rights holder's terms.
