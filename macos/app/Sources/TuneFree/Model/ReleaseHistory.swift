import Foundation

/// 展示范围为 (当前版本, GitHub 标记的最新版]，与发布时间及 API 返回顺序无关。
struct ReleaseHistory: Equatable {
    struct Entry: Equatable {
        let version: String
        let date: Date?
        let text: String

        init?(_ row: [String: Any]) {
            guard row["draft"] as? Bool != true, row["prerelease"] as? Bool != true,
                  let tag = row["tag_name"] as? String,
                  tag.range(of: #"^v?[0-9]+(\.[0-9]+)+(-mac\.[0-9]+)?$"#, options: .regularExpression) != nil
            else { return nil }
            version = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
            date = (row["published_at"] as? String).flatMap { ISO8601DateFormatter().date(from: $0) }
            let body = ReleaseHistory.readableNotes(row["body"] as? String ?? "")
            text = body.isEmpty ? (row["name"] as? String ?? "") : body
        }
    }

    private(set) var entries: [Entry]
    private(set) var incomplete = false

    init(_ latest: Entry) {
        entries = [latest]
    }

    func loading(after current: String, page: (Int) async throws -> [[String: Any]]) async -> Self {
        let latest = entries[0]
        var result = Self(latest)
        var seen = Set([latest.version])
        var number = 1
        do {
            while true {
                try Task.checkCancellation()
                let rows = try await page(number)
                if number == 1 && rows.isEmpty { result.incomplete = true }
                for row in rows {
                    guard let entry = Entry(row), Self.isNewer(entry.version, than: current),
                          !Self.isNewer(entry.version, than: latest.version) else { continue }
                    if entry.version == latest.version && result.entries[0].text.isEmpty {
                        result.entries[0] = entry
                    } else if seen.insert(entry.version).inserted {
                        result.entries.append(entry)
                    }
                }
                // GitHub 的顺序不保证按版本号排列，不能遇到一个较旧的版本就提前结束。
                if rows.count < 100 { break }
                number += 1
            }
        } catch {
            result.incomplete = true
        }
        result.entries.sort { Self.isNewer($0.version, than: $1.version) }
        return result
    }

    /// 把 3.0.1 拆成 [3, 0, 1]（旧版的 2.1.3-mac.12 是 [2, 1, 3, 12]）逐段比较
    static func numbers(_ version: String) -> [Int] {
        var out: [Int] = []
        var current = ""
        for ch in version {
            if ch.isNumber { current.append(ch) } else if !current.isEmpty { out.append(Int(current) ?? 0); current = "" }
        }
        if !current.isEmpty { out.append(Int(current) ?? 0) }
        return out
    }

    static func isNewer(_ remote: String, than local: String) -> Bool {
        let a = numbers(remote), b = numbers(local)
        guard !a.isEmpty else { return false }
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0
            let y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }

    /// 发布说明里给界面看的部分：去掉表格、代码块、校验值和页脚
    static func readableNotes(_ notes: String) -> String {
        var lines: [String] = []
        var inCode = false
        for raw in notes.replacingOccurrences(of: "\r\n", with: "\n").split(separator: "\n", omittingEmptySubsequences: false) {
            let line = String(raw)
            if line.hasPrefix("```") { inCode.toggle(); continue }
            if inCode || line.hasPrefix("|") { continue }
            if line.hasPrefix("---") || line.contains("Generated with") { break }
            if ["### 下载", "### 怎么更新", "### 校验", "### 第一次打开", "### SHA-256", "<details>"]
                .contains(where: { line.hasPrefix($0) }) { break }
            if line.hasPrefix("## TuneFree") && lines.allSatisfy({ $0.trimmingCharacters(in: .whitespaces).isEmpty }) {
                continue   // 第一行标题就是版本名，弹窗标题里已经有了
            }
            if line.hasPrefix("- ") {
                lines.append("•  " + line.dropFirst(2))
            } else if line.hasPrefix("  ") && !(lines.last ?? "").isEmpty && (lines.last ?? "").hasPrefix("•") {
                lines.append("    " + line.trimmingCharacters(in: .whitespaces))
            } else {
                lines.append(line)
            }
        }
        var text = lines.joined(separator: "\n")
        while text.contains("\n\n\n") { text = text.replacingOccurrences(of: "\n\n\n", with: "\n\n") }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
