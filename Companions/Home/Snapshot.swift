import Foundation

struct Accessory: Codable {
    let room: String?
    let name: String
    let reachable: Bool
    let readings: [String: Double]
}

struct Snapshot: Codable {
    let captured_at: Date
    let home: String
    let rooms: [String]
    let scenes: [String]
    let accessories: [Accessory]

    func save(to file: URL) throws {
        let directory = file.deletingLastPathComponent()
        let manager = FileManager.default
        try manager.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try manager.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        try encoder.encode(self).write(to: file, options: .atomic)
        try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }
}
