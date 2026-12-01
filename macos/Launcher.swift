// Splat Trails.app: a small native shell around the local web app.
// Starts the bundled Python (Resources/python) on Resources/app/launch.py, opens the browser at the address it
// reports, shows a small status window, and stops the server when you quit.

import Cocoa

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var proc: Process?
    private var url: URL?
    private var lineBuffer = ""
    private var logHandle: FileHandle?
    private var quitting = false
    private var alreadyRunning = false

    private var window: NSWindow!
    private var statusLabel: NSTextField!
    private var openButton: NSButton!

    private let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Splat Trails", isDirectory: true)
    private var logURL: URL { support.appendingPathComponent("launcher.log") }
    private let projects = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("SplatTrails", isDirectory: true)

    // MARK: lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        startServer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        openInBrowser(nil)
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let p = proc, p.isRunning else { return .terminateNow }
        quitting = true
        p.terminate()
        DispatchQueue.global().async {
            let deadline = Date().addingTimeInterval(4)
            while p.isRunning && Date() < deadline { usleep(50_000) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
            DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    // MARK: server

    private func startServer() {
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        let size = (try? FileManager.default.attributesOfItem(atPath: logURL.path)[.size] as? Int) ?? nil
        if size == nil || size! > 1_000_000 { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        logHandle = try? FileHandle(forWritingTo: logURL)
        logHandle?.seekToEndOfFile()
        logHandle?.write("\n--- \(Date()) ---\n".data(using: .utf8)!)

        let res = Bundle.main.resourceURL!
        let p = Process()
        p.executableURL = res.appendingPathComponent("python/bin/python3")
        p.arguments = ["-s", "-X", "pycache_prefix=" + support.appendingPathComponent("pycache").path,
                       res.appendingPathComponent("app/launch.py").path]
        // Not "/": with pycache_prefix, Python 3.12 fails to import path-less modules (torch makes one) from there
        p.currentDirectoryURL = support
        var env = ProcessInfo.processInfo.environment
        for k in ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV", "CONDA_PREFIX"] { env.removeValue(forKey: k) }
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty else { return }
            DispatchQueue.main.async { self?.received(data) }
        }
        p.terminationHandler = { [weak self] p in
            DispatchQueue.main.async { self?.serverExited(p.terminationStatus) }
        }
        do {
            try p.run()
            proc = p
        } catch {
            fail("Couldn't start Splat Trails: \(error.localizedDescription)")
        }
    }

    private func received(_ data: Data) {
        logHandle?.write(data)
        lineBuffer += String(decoding: data, as: UTF8.self)
        while let nl = lineBuffer.firstIndex(of: "\n") {
            let line = String(lineBuffer[..<nl])
            lineBuffer.removeSubrange(...nl)
            handle(line)
        }
    }

    private func handle(_ line: String) {
        if line.hasPrefix("SPLAT_TRAILS_URL ") || line.hasPrefix("SPLAT_TRAILS_ALREADY_RUNNING ") {
            alreadyRunning = line.hasPrefix("SPLAT_TRAILS_ALREADY_RUNNING ")
            url = URL(string: String(line.split(separator: " ", maxSplits: 1)[1]))
            openButton.isEnabled = true
            setStatus(alreadyRunning ? "Already running at \(url!.absoluteString)" : "Running at \(url!.absoluteString)")
            openInBrowser(nil)
        } else if line.hasPrefix("Setting up") {
            setStatus("Setting up for the first time. Follow along in your browser.")
        } else if line.hasPrefix("Setup finished") {
            setStatus("Running at \(url?.absoluteString ?? "")")
        }
    }

    private func serverExited(_ status: Int32) {
        proc = nil
        if quitting { return }
        if alreadyRunning && status == 0 { NSApp.terminate(nil); return }
        let tail = (try? String(contentsOf: logURL, encoding: .utf8))?.split(separator: "\n").suffix(12).joined(separator: "\n") ?? ""
        fail("Splat Trails stopped unexpectedly (code \(status)).\n\n\(tail)")
    }

    private func fail(_ message: String) {
        setStatus("Stopped.")
        openButton.isEnabled = false
        let a = NSAlert()
        a.messageText = "Splat Trails stopped"
        a.informativeText = message
        a.addButton(withTitle: "Quit")
        a.addButton(withTitle: "Show Log")
        if a.runModal() == .alertSecondButtonReturn { NSWorkspace.shared.activateFileViewerSelecting([logURL]) }
        NSApp.terminate(nil)
    }

    // MARK: actions

    @objc func openInBrowser(_ sender: Any?) {
        if let u = url { NSWorkspace.shared.open(u) }
    }

    @objc func showProjects(_ sender: Any?) {
        try? FileManager.default.createDirectory(at: projects, withIntermediateDirectories: true)
        NSWorkspace.shared.open(projects)
    }

    @objc func showLog(_ sender: Any?) {
        NSWorkspace.shared.activateFileViewerSelecting([logURL])
    }

    @objc func showWindow(_ sender: Any?) {
        window.makeKeyAndOrderFront(nil)
    }

    // MARK: UI

    private func setStatus(_ s: String) { statusLabel.stringValue = s }

    private func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        main.addItem(appItem)
        let app = NSMenu()
        app.addItem(withTitle: "About Splat Trails", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Open in Browser", action: #selector(openInBrowser(_:)), keyEquivalent: "o")
        app.addItem(withTitle: "Show Projects Folder", action: #selector(showProjects(_:)), keyEquivalent: "")
        app.addItem(withTitle: "Show Log", action: #selector(showLog(_:)), keyEquivalent: "")
        app.addItem(withTitle: "Show Status Window", action: #selector(showWindow(_:)), keyEquivalent: "0")
        app.addItem(.separator())
        app.addItem(withTitle: "Hide Splat Trails", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit Splat Trails", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = app
        let winItem = NSMenuItem()
        main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winItem.submenu = win
        NSApp.mainMenu = main
        NSApp.windowsMenu = win
    }

    private func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 178),
                          styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "Splat Trails"
        window.isReleasedWhenClosed = false
        window.center()

        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.translatesAutoresizingMaskIntoConstraints = false
        let title = NSTextField(labelWithString: "Splat Trails")
        title.font = .systemFont(ofSize: 17, weight: .semibold)
        statusLabel = NSTextField(wrappingLabelWithString: "Starting…")
        statusLabel.textColor = .secondaryLabelColor
        let hint = NSTextField(wrappingLabelWithString: "The app runs in your browser. Keep this running while you work; quit it when you're done.")
        hint.font = .systemFont(ofSize: 11)
        hint.textColor = .tertiaryLabelColor

        openButton = NSButton(title: "Open in Browser", target: self, action: #selector(openInBrowser(_:)))
        openButton.keyEquivalent = "\r"
        openButton.isEnabled = false
        let folder = NSButton(title: "Projects Folder", target: self, action: #selector(showProjects(_:)))
        let quit = NSButton(title: "Quit", target: NSApp, action: #selector(NSApplication.terminate(_:)))

        let text = NSStackView(views: [title, statusLabel, hint])
        text.orientation = .vertical
        text.alignment = .leading
        text.spacing = 4
        let top = NSStackView(views: [icon, text])
        top.alignment = .top
        top.spacing = 14
        let buttons = NSStackView(views: [quit, NSView(), folder, openButton])
        buttons.distribution = .fill
        let all = NSStackView(views: [top, buttons])
        all.orientation = .vertical
        all.alignment = .leading
        all.spacing = 16
        all.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 18, right: 20)
        all.translatesAutoresizingMaskIntoConstraints = false

        let content = NSView()
        content.addSubview(all)
        window.contentView = content
        NSLayoutConstraint.activate([
            all.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            all.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            all.topAnchor.constraint(equalTo: content.topAnchor),
            all.bottomAnchor.constraint(lessThanOrEqualTo: content.bottomAnchor),
            icon.widthAnchor.constraint(equalToConstant: 64),
            icon.heightAnchor.constraint(equalToConstant: 64),
            buttons.widthAnchor.constraint(equalTo: all.widthAnchor, constant: -40),
            text.widthAnchor.constraint(equalToConstant: 340),
        ])
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
