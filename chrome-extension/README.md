# Chrome extension / Chrome 插件

This extension uses the same capture-and-verify approach as the desktop tool, inside your current Chrome tab. It does not launch or require the EXE.

插件把桌面工具的「捕获并验证 GLB」功能移到当前标签页，不需要启动或安装 EXE。

## Install / 安装

1. Open `chrome://extensions` and enable **Developer mode / 开发者模式**.
2. Choose **Load unpacked / 加载已解压的扩展程序** and select this `chrome-extension` folder.
3. Open the extensions menu and pin **Universal GLB Grabber** if desired. / 可从扩展菜单将它固定到工具栏。

## Use / 使用

For already loaded models, click **Find loaded models / 查找已加载模型**, then click a filename. This reads the current document's resource history and downloads only the chosen GLB. It does not reload the page or start the debugger.

对于已经加载好的页面，点「查找已加载模型」，再点文件名。插件只读取当前文档的资源记录和选中的 GLB，不刷新页面，也不启用调试监听。

This list currently looks for HTTP(S) URLs ending in `.glb` in the main document's resource history. Old entries may no longer be recorded; a download may also fail if the resource expired or its origin does not allow the read. Use live capture for assets without an extension or for new requests. A configurator can preload options that are not currently selected; its components are not combined into a single model.

列表目前支持主文档资源记录中以 `.glb` 结尾的 HTTP(S) 地址。记录可能不完整，链接过期或跨域限制也可能导致无法读取。无后缀或新加载的资源可用实时捕获。配置器可能预载未选中的配件；插件不会把零件自动组装成一个模型。

### Live capture / 实时捕获

1. On the product page, click the extension and choose **Start capture / 开始捕获**.
2. Open the page's 3D preview. If the preview was already loaded, close and reopen it. If that doesn't request the model again, refresh the page **before** starting a new capture.
3. The extension saves the first verified complete GLB to Chrome Downloads and stops listening. Your tab stays open.

打开商品页，在插件里点「开始捕获」，再点击网页上的 3D 预览。如果预览已经加载过，可以关闭后重新打开；如果网页没有重新请求模型，先刷新，再启动捕获。插件将第一个通过验证的完整 GLB 保存到 Chrome 下载目录，并停止监听，不会关闭网页。

Chrome shows a debugger notice while capture is active. The extension uses the debugger to read responses on the tab you selected. It stops on success, after 60 seconds, on navigation, or when you click Stop. It does not ask for access to all websites or send model data to a third-party server.

捕获期间，Chrome 会显示调试提示。插件只监听你选中的标签页，保存后、超时 60 秒、页面跳转或手动停止时解除监听。不申请所有网站访问权限，也不把模型数据发送到第三方。

This version saves the **original GLB** up to 32 MiB. For Draco/WebP compatibility, open the saved file with the desktop tool's Blender conversion option. Partial responses, in-memory-only models and some cross-origin iframe viewers are not supported. Only capture models you have permission to use.

本版保存不超过 32 MiB 的**原始 GLB**。如需解压 Draco、转换 WebP，可把下载后文件的本地路径粘贴到桌面工具（或用 `--convert`）。不支持分段响应、纯内存模型及部分跨域 iframe 查看器。请仅获取你有权使用的模型。
