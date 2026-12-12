import Foundation

@main
struct ReleaseHistoryTests {
    static func main() async throws {
        typealias Row = [String: Any]
        let top: Row = ["tag_name": "v3.3.1", "published_at": "2026-12-12T07:00:00Z",
                        "body": "## TuneFree 3.3.1\r\n- 更新说明\r\n### 下载与更新\r\n| DMG |\n<details>"]
        let latest = ReleaseHistory.Entry(top)!
        precondition(latest.text == "•  更新说明" && latest.date != nil)
        let history = ReleaseHistory(latest)
        let rows: [Row] = [
            ["tag_name": "v3.1.0"], ["tag_name": "v3.2.0"], top,
            ["tag_name": "3.2.2", "body": "中间版本"],
            ["tag_name": "v3.2.3", "draft": true], ["tag_name": "v3.2.4", "prerelease": true],
            ["tag_name": "v4.0.0"], ["tag_name": "v3.3.1-beta"], ["tag_name": "invalid"],
        ]
        let pageOne = rows + Array(repeating: top, count: 100 - rows.count)
        let full = await history.loading(after: "3.2.0") { page in
            precondition(page <= 2)
            return page == 1 ? pageOne : [["tag_name": "v3.2.1"], ["tag_name": "v3.3.0"], ["tag_name": "v3.2.2"]]
        }
        precondition(!full.incomplete && full.entries.map(\.version) == ["3.3.1", "3.3.0", "3.2.2", "3.2.1"])
        precondition(full.entries[2].text == "中间版本")
        let one = await history.loading(after: "3.3.0") { _ in rows }
        precondition(!one.incomplete && one.entries == [latest])
        let redirected = ReleaseHistory(ReleaseHistory.Entry(["tag_name": "v3.3.1"])!)
        let recovered = await redirected.loading(after: "3.3.0") { _ in rows }
        precondition(recovered == one)
        let offline = await history.loading(after: "3.2.0") { _ in throw URLError(.timedOut) }
        precondition(offline.incomplete && offline.entries == [latest])
        let partial = await history.loading(after: "3.2.0") { page in
            if page == 1 { return pageOne }
            throw URLError(.badServerResponse)
        }
        precondition(partial.incomplete && partial.entries.map(\.version) == ["3.3.1", "3.2.2"])
        precondition(ReleaseHistory.isNewer("3.10.0", than: "3.9.9"))
        precondition(ReleaseHistory.isNewer("2.1.3-mac.10", than: "2.1.3-mac.9"))
        precondition(!ReleaseHistory.isNewer("3.3.1", than: "3.3.1"))

        if let path = CommandLine.arguments.dropFirst().first {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            let releases = try JSONSerialization.jsonObject(with: data) as! [Row]
            let live = await history.loading(after: "3.2.0") { _ in releases }
            precondition(live.entries.map(\.version) == full.entries.map(\.version))
            precondition(live.entries.allSatisfy { !$0.text.isEmpty && !$0.text.contains("### 下载") })
        }
        print("ReleaseHistory tests passed")
    }
}
