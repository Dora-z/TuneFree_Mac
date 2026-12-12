import Foundation

/// 找到并驱动 Python 后端（`--json` 事件流）。
///
/// 查找顺序：
/// 1. App 包内 `Contents/Resources/TuneFreeBackend/TuneFreeBackend`（发布版，自带 Python + ffmpeg）
/// 2. 环境变量 `TUNEFREE_BACKEND_SRC` 指向的源码目录（含 main.py）
/// 3. 从可执行文件位置往上找 `main.py + tunefree_backend/`（开发时 `swift run`）
struct BackendLocator {
    enum Kind { case bundled(URL), source(URL) }

    static func locate() -> Kind? {
        let fm = FileManager.default
        if let res = Bundle.main.resourceURL {
            let bin = res.appendingPathComponent("TuneFreeBackend/TuneFreeBackend")
            if fm.isExecutableFile(atPath: bin.path) { return .bundled(bin) }
        }
        if let env = ProcessInfo.processInfo.environment["TUNEFREE_BACKEND_SRC"] {
            let url = URL(fileURLWithPath: env)
            if fm.fileExists(atPath: url.appendingPathComponent("main.py").path) { return .source(url) }
        }
        var dir = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
        for _ in 0..<8 {
            if fm.fileExists(atPath: dir.appendingPathComponent("main.py").path),
               fm.fileExists(atPath: dir.appendingPathComponent("tunefree_backend").path) {
                return .source(dir)
            }
            dir.deleteLastPathComponent()
        }
        return nil
    }

    static func command(_ args: [String]) -> (URL, [String])? {
        switch locate() {
        case .bundled(let bin)?:
            return (bin, args)
        case .source(let dir)?:
            return (URL(fileURLWithPath: "/usr/bin/env"),
                    ["python3", dir.appendingPathComponent("main.py").path] + args)
        case nil:
            return nil
        }
    }

    static var isBundled: Bool {
        if case .bundled? = locate() { return true }
        return false
    }

    /// 给界面上的状态指示用：内置 ffmpeg 或系统 ffmpeg
    static func ffmpegPath() -> String? {
        let fm = FileManager.default
        if case .bundled(let bin)? = locate() {
            let ff = bin.deletingLastPathComponent().appendingPathComponent("ffmpeg").path
            if fm.isExecutableFile(atPath: ff) { return ff }
        }
        for p in ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]
        where fm.isExecutableFile(atPath: p) { return p }
        return nil
    }
}

/// 起一个后端进程，逐行把 JSON 事件丢回主线程。
final class BackendProcess {
    private let process = Process()
    private let onEvent: ([String: Any]) -> Void
    private let onExit: (Int32) -> Void
    private let onRawLine: (String) -> Void

    init(args: [String],
         onEvent: @escaping ([String: Any]) -> Void,
         onRawLine: @escaping (String) -> Void = { _ in },
         onExit: @escaping (Int32) -> Void) throws {
        self.onEvent = onEvent
        self.onExit = onExit
        self.onRawLine = onRawLine

        guard let (exe, fullArgs) = BackendLocator.command(args) else {
            throw NSError(domain: "TuneFree", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "找不到后端程序（TuneFreeBackend）"])
        }
        process.executableURL = exe
        process.arguments = fullArgs

        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["LANG"] = env["LANG"] ?? "zh_CN.UTF-8"
        // 从 Finder 启动的 App 拿到的 PATH 很短，补上 Homebrew 的位置
        let extra = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        env["PATH"] = (env["PATH"].map { $0 + ":" } ?? "") + extra
        process.environment = env

        let out = Pipe()
        let err = Pipe()
        process.standardOutput = out
        process.standardError = err
        process.standardInput = FileHandle.nullDevice

        try process.run()
        // 每条管道只有一个读取者。两边都读到 EOF 并提交尾批事件后才允许界面结算。
        let readers = DispatchGroup()
        for (pipe, json) in [(out, true), (err, false)] {
            DispatchQueue.global(qos: .userInitiated).async(group: readers) {
                self.read(pipe.fileHandleForReading, json: json)
            }
        }
        readers.notify(queue: .global(qos: .userInitiated)) {
            self.process.waitUntilExit()
            let code = self.process.terminationStatus
            DispatchQueue.main.async { self.onExit(code) }
        }
    }

    private func read(_ handle: FileHandle, json: Bool) {
        var buffer = Data()
        while true {
            let chunk = handle.availableData
            if chunk.isEmpty && buffer.isEmpty { break }
            if chunk.isEmpty { buffer.append(0x0A) } else { buffer.append(chunk) }
            var batch: [() -> Void] = []
            var start = buffer.startIndex
            while let end = buffer[start...].firstIndex(of: 0x0A) {
                let line = buffer[start..<end]
                start = end + 1
                guard !line.isEmpty else { continue }
                if json, let event = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                    batch.append { self.onEvent(event) }
                } else if let text = String(data: line, encoding: .utf8) {
                    batch.append { self.onRawLine(text) }
                }
            }
            buffer.removeSubrange(buffer.startIndex..<start)
            if !batch.isEmpty {
                DispatchQueue.main.async { [batch] in batch.forEach { $0() } }
            }
            if chunk.isEmpty { break }
        }
    }

    /// 发 SIGINT：后端会把当前文件做完再退出（退出码 130）
    func cancel() {
        if process.isRunning { process.interrupt() }
    }

    func terminate() {
        if process.isRunning { process.terminate() }
    }
}
