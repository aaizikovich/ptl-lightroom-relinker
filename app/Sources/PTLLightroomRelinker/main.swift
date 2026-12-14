// PTL Lightroom Relinker: a Mac window around the relinker's page.
//
// The app starts its own Python (Contents/MacOS/relinker-engine) with the relinker
// (Contents/Resources/app/lrc_relink), which serves the page on 127.0.0.1 with a secret token,
// and shows that page here. Quitting the app stops the engine.

import AppKit
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var engine: Process?
    private var lifeline: Pipe?      // the engine stops when this pipe closes, even if the app crashes
    private var pageURL: URL?
    private var output = ""
    private var quitting = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        webView = WKWebView(frame: .zero, configuration: config)
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "PTL Lightroom Relinker"
        window.minSize = NSSize(width: 860, height: 560)
        window.tabbingMode = .disallowed
        window.contentView = webView
        window.setFrameAutosaveName("Main")
        if !window.setFrameUsingName("Main") { window.center() }
        window.makeKeyAndOrderFront(nil)
        showMessage("Starting…")
        startEngine()
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        engine?.terminate()
    }

    // MARK: - The engine

    private func startEngine() {
        let bundle = Bundle.main
        let resources = bundle.resourceURL!
        let bundled = bundle.bundleURL.appendingPathComponent("Contents/MacOS/relinker-engine")
        let p = Process()
        var env = ["HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                   "PYTHONPATH": resources.appendingPathComponent("app").path,
                   "PYTHONNOUSERSITE": "1", "PYTHONSAFEPATH": "1", "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONUNBUFFERED": "1", "LANG": "en_US.UTF-8"]
        if FileManager.default.isExecutableFile(atPath: bundled.path) {
            p.executableURL = bundled
            env["PYTHONHOME"] = resources.appendingPathComponent("python").path
            p.arguments = ["-m", "lrc_relink", "serve", "--no-browser", "--until-stdin-closes"]
        } else {  // a build without its own Python: use the Mac's
            p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            p.arguments = ["python3", "-m", "lrc_relink", "serve", "--no-browser", "--until-stdin-closes"]
        }
        if let demo = ProcessInfo.processInfo.environment["LRC_RELINK_DEMO"] { env["LRC_RELINK_DEMO"] = demo }
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        let life = Pipe()
        p.standardInput = life
        lifeline = life
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.engineSaid(text) }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async { self?.engineStopped(proc.terminationStatus) }
        }
        do {
            try p.run()
            engine = p
        } catch {
            showMessage("The relinker could not start: \(error.localizedDescription)")
        }
    }

    private func engineSaid(_ text: String) {
        output += text
        if output.count > 20000 { output = String(output.suffix(20000)) }
        guard pageURL == nil else { return }
        for line in output.split(separator: "\n") where line.hasPrefix("Open: ") {
            if let url = URL(string: String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)) {
                pageURL = url
                webView.load(URLRequest(url: url))
            }
        }
    }

    private func engineStopped(_ status: Int32) {
        guard !quitting else { return }
        showMessage("The relinker stopped (code \(status)). Quit the app and open it again.<pre>\(escape(String(output.suffix(3000))))</pre>")
    }

    // MARK: - The page

    private func showMessage(_ html: String) {
        let page = """
        <html><head><style>body{font:14px -apple-system,sans-serif;color:#6b6a66;display:flex;align-items:center;
        justify-content:center;height:90vh;margin:0;text-align:center}@media(prefers-color-scheme:dark){body{color:#a09f9a}}
        pre{text-align:left;font-size:11px;max-width:80vw;white-space:pre-wrap}</style></head><body><div>\(html)</div></body></html>
        """
        webView.loadHTMLString(page, baseURL: nil)
    }

    private func escape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
    }

    private func isOwnPage(_ url: URL?) -> Bool {
        guard let url, let own = pageURL else { return url?.scheme == "about" }
        return url.host == own.host && url.port == own.port
    }

    // Links to other sites (the coffee link, the README) open in the browser.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, action.navigationType == .linkActivated, !isOwnPage(url) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
    }

    // RELINKER_SNAPSHOT=<file.png>: once the page has loaded, save a picture of the window and
    // quit. Used to check a build and to make the README's pictures. RELINKER_SNAPSHOT_JS runs
    // first (to click Scan, say), RELINKER_SNAPSHOT_WAIT seconds later (2.5 if not given) the
    // picture is taken, of a window RELINKER_SNAPSHOT_SIZE big ("1180x900").
    private var snapshotTaken = false

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let env = ProcessInfo.processInfo.environment
        guard let out = env["RELINKER_SNAPSHOT"], !snapshotTaken, pageURL != nil, isOwnPage(webView.url) else { return }
        snapshotTaken = true
        if let size = env["RELINKER_SNAPSHOT_SIZE"]?.split(separator: "x").compactMap({ Double($0) }), size.count == 2 {
            window.setContentSize(NSSize(width: size[0], height: size[1]))
        }
        let wait = Double(env["RELINKER_SNAPSHOT_WAIT"] ?? "") ?? 2.5
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
            if let js = env["RELINKER_SNAPSHOT_JS"] { webView.evaluateJavaScript(js, completionHandler: nil) }
            DispatchQueue.main.asyncAfter(deadline: .now() + wait) {
                webView.takeSnapshot(with: nil) { image, _ in
                    if let image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                       let png = rep.representation(using: .png, properties: [:]) {
                        try? png.write(to: URL(fileURLWithPath: out))
                    }
                    NSApp.terminate(nil)
                }
            }
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    // MARK: - Menus

    private func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About PTL Lightroom Relinker",
                        action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide PTL Lightroom Relinker", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit PTL Lightroom Relinker", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        viewItem.submenu = view
        main.addItem(viewItem)

        let windowItem = NSMenuItem()
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = win
        main.addItem(windowItem)
        NSApp.mainMenu = main
        NSApp.windowsMenu = win
    }

    @objc private func reload() {
        if let url = pageURL { webView.load(URLRequest(url: url)) }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
